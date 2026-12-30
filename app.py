from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import gzip
import hmac
import html
import io
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import yfinance as yf
from zoneinfo import ZoneInfo

APP_VERSION = "v11.3"

st.set_page_config(
    page_title=f"미국주식 쉬운 가격 지도 {APP_VERSION}",
    page_icon="🗺️",
    layout="centered",
)

KST = timezone(timedelta(hours=9))
BASELINE_DATE = "2026-12-24"
BASELINE_EXPIRE_DAYS = 5
CALENDAR_UPDATED = "2026-12-30"
LOW_LIQ_OI_THRESHOLD = 5000
DEFAULT_TICKERS = ["QQQ", "GOOGL", "ANT", "SPCX", "PLTR", "ANET", "NVDA", "AMZN", "META"]

# 야후 옵션 일시 지연 또는 초기 빠른 로딩용 검증 기준값 (2026-12-24 마감 기준)
BASELINE_CHANNELS = {
    "QQQ":   {"spot": 680.84, "s_fl": 670.0, "s_ce": 680.0, "l_fl": 600.0, "l_ce": 700.0, "al": 673.0, "center": 667.0, "oi_pc": 1.21, "iv": 17.7, "tot_oi": 1200000},
    "GOOGL": {"spot": 292.95, "s_fl": 275.0, "s_ce": 300.0, "l_fl": 250.0, "l_ce": 306.0, "al": 274.3, "center": 285.0, "oi_pc": 0.70, "iv": 30.7, "tot_oi": 350000},
    "ANT":   {"spot": 157.08, "s_fl": 140.0, "s_ce": 160.0, "l_fl": 100.0, "l_ce": 175.0, "al": 140.0, "center": 125.0, "oi_pc": 1.22, "iv": 71.6, "tot_oi": 180000},
    "SPCX":  {"spot": 155.18, "s_fl": 145.0, "s_ce": 160.0, "l_fl": 135.0, "l_ce": 166.0, "al": 146.6, "center": 145.0, "oi_pc": 0.90, "iv": 42.7, "tot_oi": 90000},
    "PLTR":  {"spot": 208.16, "s_fl": 200.0, "s_ce": 210.0, "l_fl": 150.0, "l_ce": 225.0, "al": 181.6, "center": 180.0, "oi_pc": 0.94, "iv": 38.6, "tot_oi": 420000},
    "ANET":  {"spot": 234.58, "s_fl": 220.0, "s_ce": 240.0, "l_fl": 165.0, "l_ce": 255.0, "al": 175.9, "center": 150.0, "oi_pc": 0.98, "iv": 49.8, "tot_oi": 3200},
    "NVDA":  {"spot": 141.86, "s_fl": 135.0, "s_ce": 140.0, "l_fl": 120.0, "l_ce": 155.0, "al": 134.0, "center": 155.0, "oi_pc": 0.73, "iv": 45.7, "tot_oi": 1800000},
    "AMZN":  {"spot": 274.25, "s_fl": 260.0, "s_ce": 275.0, "l_fl": 230.0, "l_ce": 288.0, "al": 240.0, "center": 250.0, "oi_pc": 0.58, "iv": 28.4, "tot_oi": 510000},
    "META":  {"spot": 736.93, "s_fl": 700.0, "s_ce": 750.0, "l_fl": 500.0, "l_ce": 766.0, "al": 601.2, "center": 665.0, "oi_pc": 0.70, "iv": 30.7, "tot_oi": 290000},
}

MACRO_SPECS = [
    {"key": "VIX", "label": "공포지수(VIX)", "tickers": ["^VIX"], "warn": 20.0, "danger": 25.0, "fmt": "{:.1f}", "scale_10y": False, "rule": "20 경계 / 25 위험"},
    {"key": "US10Y", "label": "미국 10년 금리", "tickers": ["^TNX"], "warn": 4.80, "danger": 5.00, "fmt": "{:.2f}%", "scale_10y": True, "rule": "4.8% 경계 / 5.0% 위험"},
    {"key": "DXY", "label": "달러 지수(DXY)", "tickers": ["DX-Y.NYB", "DX=F"], "warn": 104.0, "danger": 106.0, "fmt": "{:.1f}", "scale_10y": False, "rule": "104 경계 / 106 위험"},
    {"key": "BRENT", "label": "국제유가(브렌트)", "tickers": ["BZ=F"], "warn": 85.0, "danger": 90.0, "fmt": "${:.1f}", "scale_10y": False, "rule": "$85 경계 / $90 위험"},
    {"key": "WTI", "label": "국제유가(WTI)", "tickers": ["CL=F"], "warn": 80.0, "danger": 85.0, "fmt": "${:.1f}", "scale_10y": False, "rule": "$80 경계 / $85 위험"},
]

# FRED 3단 신용 방화벽 (전체 HY -> 중위권 Single-B -> 최하위 CCC)
FRED_CREDIT_SPECS = [
    {"key": "HY_OAS", "series": "BAMLH0A0HYM2", "label": "하이일드 전체 (HY)", "warn": 350.0, "danger": 450.0, "lt_avg": 514.0, "rule": "350bp 경계 / 450bp 위험", "role": "미국 기업 신용 전반(시스템 전이 판별)"},
    {"key": "B_OAS", "series": "BAMLH0A2HYB", "label": "중위권 정크 (Single-B)", "warn": 430.0, "danger": 550.0, "lt_avg": 515.0, "rule": "430bp 경계 / 550bp 위험", "role": "최하위 위기가 중위권으로 번지는 방화벽"},
    {"key": "CCC_OAS", "series": "BAMLH0A3HYC", "label": "최하위 한계기업 (CCC)", "warn": 1200.0, "danger": 1500.0, "lt_avg": 1099.0, "rule": "1,200bp 경계 / 1,500bp 위험", "role": "고차입·한계 차입자(네오클라우드·부실 중소) 스트레스"},
]

INDEX_SPECS = [
    {"key": "SPX", "label": "S&P 500", "tickers": ["^GSPC", "SPY"], "fmt": "{:,.2f}"},
    {"key": "NDX", "label": "나스닥", "tickers": ["^IXIC", "QQQ"], "fmt": "{:,.2f}"},
    {"key": "DJI", "label": "다우존스", "tickers": ["^DJI", "DIA"], "fmt": "{:,.2f}"},
    {"key": "RUT", "label": "러셀2000", "tickers": ["^RUT", "IWM"], "fmt": "{:,.2f}"},
    {"key": "SOX", "label": "반도체(SOX)", "tickers": ["^SOX", "SOXX"], "fmt": "{:,.2f}"},
]

KR_MARKET_SPECS = [
    {"key": "USDKRW", "label": "원/달러 환율", "tickers": ["KRW=X"], "fmt": "{:,.1f}원"},
    {"key": "KOSPI", "label": "코스피", "tickers": ["^KS11"], "fmt": "{:,.2f}"},
    {"key": "KOSDAQ", "label": "코스닥", "tickers": ["^KQ11"], "fmt": "{:,.2f}"},
]

SECTOR_ETFS = {
    "XLK": "정보기술(IT)",
    "XLC": "커뮤니케이션",
    "XLF": "금융",
    "XLE": "에너지",
    "XLY": "경기소비",
    "XLP": "필수소비",
    "XLV": "헬스케어",
    "XLI": "산업재",
    "XLB": "소재",
    "XLRE": "부동산",
    "XLU": "유틸리티",
}

# date와 et는 미국 동부 날짜·시각이다 (옵션 만기와 비교하는 데 쓴다). 화면에는 event_kst가 한국시간으로 바꿔 보여 준다.
# sess: 그날 정규장 전체에 걸친 일정, after: 장 마감 뒤 발표, kind: 결과와 시장 반응을 보여 줄 지표
EVENT_CALENDAR = [
    {"date": "2026-12-28", "sess": True, "cat": "정책·이슈", "imp": "🔴 최상", "title": "미국 재개장(거래량 정상화) · 싱가포르 메가스피드 기소 예정", "tickers": "NVDA, QQQ", "check": "연휴 후 거래량 복귀 속 반도체 2차 약세 여부 및 $140·$134 방어 체크", "source": "NBC News", "url": "https://www.nbcnews.com/business/corporations/megaspeed-facing-criminal-charges-singapore-rcna616278"},
    {"date": "2026-12-28", "et": "09:30", "cat": "정책·이슈", "imp": "🔴 최상", "title": "트럼프 쿠바 공습 관련 기자회견 (마러라고)", "tickers": "전 종목, 유가", "check": "추가 공습이나 쿠바 보복 여부, 유가와 VIX 반응 확인", "source": "NBC News", "url": "https://www.nbcnews.com/world/cuba/live-blog/live-updates-us-launches-precision-strike-cuba-trump-rcna616709"},
    {"date": "2026-12-28", "et": "10:30", "cat": "정책·이슈", "imp": "🔴 최상", "title": "트럼프 대통령 연설 (주제 미공개)", "tickers": "전 종목", "check": "쿠바·관세·반도체 수출 규제 발언과 QQQ·유가·VIX 반응 확인", "source": "Investing.com 경제 캘린더", "url": "https://kr.investing.com/economic-calendar/"},
    {"date": "2026-12-28", "et": "11:00", "cat": "정책·이슈", "imp": "🟠 상", "title": "트럼프 법안 서명식 (법안 이름 미공개)", "tickers": "NVDA, 전 종목", "check": "대중 칩법안(S.6088)인지는 확인되지 않음 — 서명 여부 뉴스 확인", "source": "대통령 일정 보도", "url": "https://conservativedailynews.com/2026/12/president-donald-trumps-schedule-for-monday-december-28-2026/"},
    {"date": "2026-12-28", "et": "11:30", "cat": "금리·물가", "imp": "🟠 상", "title": "미국 국채 2년물 입찰", "tickers": "2년 금리, 전 종목", "check": "수요가 약하면 금리가 오를 수 있음", "source": "미 재무부", "url": "https://www.treasurydirect.gov/auctions/upcoming/"},
    {"date": "2026-12-28", "et": "13:00", "cat": "금리·물가", "imp": "🟠 상", "title": "미국 국채 5년물 입찰", "tickers": "10년 금리, 전 종목", "check": "수요가 약하면 10년물 5%대 추가 상승 주의", "source": "미 재무부", "url": "https://www.treasurydirect.gov/auctions/upcoming/"},
    {"date": "2026-12-29", "et": "13:00", "cat": "금리·물가", "imp": "🟠 상", "title": "미국 국채 7년물 입찰 (440억 달러)", "tickers": "10년 금리, 전 종목", "check": "수요가 약하면 10년물 5%대 추가 상승 주의", "source": "미 재무부", "url": "https://www.treasurydirect.gov/auctions/upcoming/"},
    {"date": "2026-12-30", "et": "14:00", "cat": "금리·물가", "imp": "🔴 최상", "title": "12월 FOMC 회의록 공개", "tickers": "QQQ, 전 종목", "check": "내년 3회 인상을 찍은 위원 8명의 논리와 매파 강도 확인", "source": "연준(Fed)", "url": "https://www.federalreserve.gov/newsevents/2026-december.htm"},
    {"date": "2027-01-01", "et": "23:59", "cat": "정책·이슈", "imp": "🔴 최상", "title": "대중 칩법안(S.6088) 서명 없이 자동 확정 예정", "tickers": "NVDA, 반도체", "check": "트럼프가 12/27 '서명도 거부권도 안 한다'고 밝힘(12/24 서명 발언 번복). 이날까지 거부권이 없으면 법이 됨 — 마음을 바꿔 거부하는지, 중국이 희토류로 보복하는지 확인", "source": "헤럴드경제 (12/28)", "url": "https://biz.heraldcorp.com/article/10981080"},
    {"date": "2027-01-04", "sess": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽 1/5 락업 해제 직전 마지막 거래일", "tickers": "ANT", "check": "락업 해제 전 단기 급등분 분할 익절 마감 시점", "source": "SEC 공시", "url": "https://www.sec.gov/edgar/searchedgar/companysearch"},
    {"date": "2027-01-05", "sess": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 보호예수 해제 (최대 3.03억 주)", "tickers": "ANT", "check": "11/19·12/15에 이어 세 번째 해제. 대규모 매물이 나올 수 있어, 그날 주가와 거래량 확인", "source": "SEC 공시", "url": "https://www.sec.gov/edgar/searchedgar/companysearch"},
    {"date": "2027-01-08", "et": "08:30", "kind": "고용", "cat": "금리·물가", "imp": "🔴 최상", "title": "[핵심 주] 미국 12월 고용 보고서", "tickers": "QQQ, 전 종목", "check": "고용 둔화 여부 확인", "source": "미 노동통계국(BLS)", "url": "https://www.bls.gov/schedule/news_release/empsit.htm"},
    {"date": "2027-01-10", "cat": "정책·이슈", "imp": "🔴 최상", "title": "[핵심 주] 중국 희토류 수출통제 유예 기존 만료일", "tickers": "NVDA, 반도체", "check": "칩법안이 1/1 확정되면 중국이 유예를 끝내 보복할 수 있음 — 유예 연장 새 고시가 나오는지 확인", "source": "중국 상무부 공고 보도", "url": "https://theoregongroup.com/latest-news/china-rare-earth-export-controls-pause-extended-january-10/"},
    {"date": "2027-01-12", "et": "13:00", "cat": "정책·이슈", "imp": "🟠 상", "title": "[핵심 주] 텍사스 주의회 개원", "tickers": "QQQ, 전 종목", "check": "텍사스 AI 데이터센터 전력 규제안 체크", "source": "텍사스 입법위원회", "url": "https://tlc.texas.gov/docs/legref/Dates-of-Interest.pdf"},
    {"date": "2027-01-13", "et": "08:30", "kind": "CPI", "cat": "금리·물가", "imp": "🔴 최상", "title": "[핵심 주] 미국 12월 소비자물가(CPI) 발표", "tickers": "QQQ, 10년 금리", "check": "연초 가격 인상으로 물가가 다시 튀는지 확인 (1월 최대 변수)", "source": "미 노동통계국(BLS)", "url": "https://www.bls.gov/schedule/news_release/cpi.htm"},
    {"date": "2027-01-14", "et": "08:30", "kind": "PPI", "cat": "금리·물가", "imp": "🟠 상", "title": "[핵심 주] 미국 12월 생산자물가(PPI) 발표", "tickers": "QQQ, 10년 금리", "check": "전날 CPI와 같은 방향인지 확인", "source": "미 노동통계국(BLS)", "url": "https://www.bls.gov/schedule/news_release/ppi.htm"},
    {"date": "2027-01-14", "cat": "금리·물가", "imp": "🟠 상", "title": "[핵심 주] 연준 단기채 매입(RMP) 1차 종료 / 한은 금통위", "tickers": "QQQ, 원/달러", "check": "연준 유동성 공급 연장 여부 및 한국 기준금리 결정", "source": "뉴욕연은 / 한국은행", "url": "https://www.newyorkfed.org/markets/opolicy/operating_policy_25"},
    {"date": "2027-01-15", "sess": True, "cat": "세금·만기", "imp": "🔴 최상", "title": "1월 정기 옵션 만기일 (월물 풋 집중)", "tickers": "QQQ, NVDA, GOOGL, ANT", "check": "1월 중순 대규모 월물 옵션 만기 — 만기 전후 흔들림 주의", "source": "Cboe", "url": "https://www.cboe.com/"},
    {"date": "2027-01-19", "sess": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 보호예수 해제 (최대 3.53억 주)", "tickers": "ANT", "check": "네 번째 해제. 1월 하순 추가 매물 소화 및 바닥 다지기 여부 확인", "source": "SEC 공시", "url": "https://www.sec.gov/edgar/searchedgar/companysearch"},
    {"date": "2027-01-19", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🟠 상", "title": "스페이스X(SPCX) 4분기 실적 (1/20–2/10 사이 예상, 미확정)", "tickers": "SPCX", "check": "SPCX 설비투자 부담 및 의회 스타링크 조사 이슈 확인", "source": "Earnings Whispers 예상", "url": "https://earningswhispers.com/stocks/SPCX"},
    {"date": "2027-01-25", "cat": "정책·이슈", "imp": "🟠 상", "title": "USTR 301조 관세 공청회 시작 (한국 포함 14개국)", "tickers": "QQQ, 전 종목", "check": "공급 과잉 관세안 공청회 — 한국 관세율 변화 여부 확인", "source": "미 연방관보", "url": "https://regulations.justia.com/regulations/fedreg/2026/12/03/2026-24555.html"},
    {"date": "2027-01-27", "et": "14:00", "kind": "FOMC", "cat": "금리·물가", "imp": "🔴 최상", "title": "미국 1월 FOMC 기준금리 결정", "tickers": "QQQ, 전 종목", "check": "추가 인상(선물 80%대 반영) vs 동결 · 3월 추가 인상 시사 여부", "source": "연준(Fed)", "url": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"},
    {"date": "2027-01-27", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "메타(META) 4분기 실적 (예상일, 미확정)", "tickers": "META", "check": "2027년 AI 투자(CapEx)·현금흐름 복귀 확인. FOMC 당일이라 변동성 주의", "source": "메타 IR (확정일 확인용)", "url": "https://investor.atmeta.com/"},
    {"date": "2027-01-27", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "마이크로소프트(MSFT) 10–12월 실적 (예상일, 미확정)", "tickers": "MSFT", "check": "2027년 AI 투자(CapEx) 계획 확인 — 엔비디아·아리스타 매출과 연결. 오픈AI·앤트로픽 지분 손익이 섞이니 영업이익으로 확인. 확정일은 보통 1월 초에 공지", "source": "마이크로소프트 IR (확정일 확인용)", "url": "https://www.microsoft.com/en-us/investor"},
    {"date": "2027-01-28", "et": "08:30", "kind": "PCE", "cat": "금리·물가", "imp": "🟠 상", "title": "미국 12월 PCE 물가 · 4분기 GDP 발표", "tickers": "QQQ, 10년 금리", "check": "11월(3.8% / 근원 3.4%) 대비 둔화 여부", "source": "미 경제분석국(BEA)", "url": "https://www.bea.gov/news/schedule"},
    {"date": "2027-02-01", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "팔란티어(PLTR) 4분기 실적 발표 (예상일, 미확정)", "tickers": "PLTR", "check": "실적 전후 ±15% 큰 변동성 예고 — 새 계약 증가율과 다음 분기 전망 확인", "source": "Palantir IR (확정일 확인용)", "url": "https://investors.palantir.com/"},
    {"date": "2027-02-02", "sess": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 보호예수 해제 (최대 3.53억 주)", "tickers": "ANT", "check": "다섯 번째 해제. 날짜 확정 물량은 여기까지이며, 실적 후 더 큰 물량 대기 (맨 아래 '날짜 미정' 참고)", "source": "SEC 공시", "url": "https://www.sec.gov/edgar/searchedgar/companysearch"},
    {"date": "2027-02-03", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "구글(GOOGL) 4분기 실적 (예상일, 미확정)", "tickers": "GOOGL", "check": "2027년 AI 투자(CapEx)·현금흐름 복귀 확인. 앤트로픽 지분 평가이익으로 순이익과 현금이 부풀 수 있으니 영업이익과 지분 제외 실적으로 확인", "source": "알파벳 IR (확정일 확인용)", "url": "https://abc.xyz/investor/"},
    {"date": "2027-02-04", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "아마존(AMZN) 4분기 실적 (예상일, 미확정)", "tickers": "AMZN", "check": "2027년 AI 투자(CapEx)·현금흐름 복귀 확인. 앤트로픽 지분 평가이익으로 순이익과 현금이 부풀 수 있으니 영업이익과 지분 제외 실적으로 확인", "source": "아마존 IR (확정일 확인용)", "url": "https://ir.aboutamazon.com/"},
    {"date": "2027-02-11", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🟠 상", "title": "아리스타(ANET) 4분기 실적 (2/10–2/12 사이 예상, 미확정)", "tickers": "ANET", "check": "빅테크 AI 투자(CapEx)가 네트워크 장비 주문으로 이어지는지 확인", "source": "아리스타 IR (확정일 확인용)", "url": "https://investors.arista.com/"},
    {"date": "2027-02-17", "cat": "정책·이슈", "imp": "🟠 상", "title": "해외 데이터센터 대중국 라이선스 마감", "tickers": "NVDA, ANET", "check": "해외 AI 칩 우회 규제 강도 확인", "source": "King & Spalding 해설", "url": "https://www.kslaw.com/insights/articles/bis-issues-interim-final-rule-addressing-remote-access-to-american-super-intelligence-technology"},
    {"date": "2027-02-23", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "엔비디아(NVDA) 4분기 실적 (2/24–3/4 사이 예상, 미확정)", "tickers": "NVDA", "check": "2027년 AI 투자(CapEx) 수요와 NVDA DSO(64일) 개선 확인", "source": "엔비디아 IR (확정일 확인용)", "url": "https://investor.nvidia.com/"},
    {"date": "2027-03-19", "sess": True, "cat": "세금·만기", "imp": "🟠 상", "title": "1분기 대형 옵션 만기 (네 마녀의 날)", "tickers": "QQQ, ANT", "check": "QQQ $670 대형 하락 보험 만기 — 1분기 변동성 마무리 구간", "source": "Cboe", "url": "https://www.cboe.com/"},
    {"date": "2027-03-24", "et": "16:00", "after": True, "cat": "락업·실적", "imp": "🟠 상", "title": "마이크론(MU) 12–2월 실적 (예상일, 미확정)", "tickers": "MU", "check": "메모리 가격과 매출총이익률(87% 예상)이 유지되는지 확인 — 메모리 사이클이 꺾이는지 볼 자리. 투자 지분 손익이 섞이니 영업이익으로 확인", "source": "마이크론 IR (확정일 확인용)", "url": "https://investors.micron.com/"},
    {"date": "2027-04-15", "cat": "세금·만기", "imp": "🟠 상", "title": "미국 기업·개인 세금 납부 마감", "tickers": "전 종목", "check": "기업과 개인이 세금을 내며 시중 자금이 재무부로 빠지는 시기 — 단기 금리와 유동성 확인", "source": "연준 연구 노트", "url": "https://www.federalreserve.gov/econres/notes/feds-notes/fiscal-flow-volatility-and-reserves-20191216.html"},
    {"date": "2027-05-17", "sess": True, "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 최대 30억 주 해제 시한", "tickers": "ANT", "check": "2027년 1분기 실적을 먼저 발표하면 그 2거래일 뒤로 앞당겨짐", "source": "SEC 공시", "url": "https://www.sec.gov/edgar/searchedgar/companysearch"},
    {"date": "2027-06-15", "cat": "세금·만기", "imp": "🟡 중", "title": "미국 기업 2분기 예상 세금 납부 마감", "tickers": "전 종목", "check": "분기 세금 납부로 시중 자금이 재무부로 빠지는 시기 — 단기 금리 확인", "source": "연준 연구 노트", "url": "https://www.federalreserve.gov/econres/notes/feds-notes/fiscal-flow-volatility-and-reserves-20191216.html"},
    {"date": "2027-07-10", "cat": "정책·이슈", "imp": "🟡 중", "title": "미·중 무역 휴전 6개월 연장 만료", "tickers": "NVDA, QQQ", "check": "부산 합의 연장 기한 (단, 희토류 유예 및 칩법안 변수 상시 주의)", "source": "미 재무부 / USTR", "url": "https://home.treasury.gov/"},
]

# 지난 주요 지표: 발표값, 예상, 그날 시장 (QQQ 종가 변화율 %, 10년 금리 전날→그날 종가). 새 지표의 발표값은 직접 넣는다
MACRO_RESULTS = [
    {"date": "2026-12-23", "et": "08:30", "kind": "PCE", "title": "11월 PCE 물가", "out": "근원 3.4% (예상 3.3%) · 전체 3.8% (예상 3.7%)", "tone": "예상보다 높음", "qqq": 1.2, "y10": (5.02, 5.03), "note": "물가는 높았지만 반도체주가 반등했습니다."},
    {"date": "2026-12-10", "et": "08:30", "kind": "CPI", "title": "11월 소비자물가(CPI)", "out": "전체 3.7% · 근원 2.9% (둘 다 예상과 같음)", "tone": "예상과 같음", "qqq": -3.2, "y10": (4.92, 4.93), "note": "물가보다 전날 금리 인상과 AI 투자금 걱정이 하락 이유로 꼽혔습니다."},
    {"date": "2026-12-09", "et": "14:00", "kind": "FOMC", "title": "12월 FOMC 금리 결정", "out": "0.25%p 인상 (4.00–4.25%) · 2027년 말 금리 전망 4.1% → 4.6%", "tone": "추가 인상 예고", "qqq": 0.6, "y10": (5.01, 4.92), "note": "S&P 500은 발표 뒤 1.4%까지 빠졌다가 모두 되돌렸습니다."},
    {"date": "2026-12-04", "et": "08:30", "kind": "고용", "title": "11월 고용 보고서", "out": "일자리 6천 개 감소 (예상 8만–9만 개 증가) · 실업률 4.0%", "tone": "예상보다 약함", "qqq": -2.6, "y10": (5.08, 5.01), "note": ""},
    {"date": "2026-11-10", "et": "08:30", "kind": "CPI", "title": "10월 소비자물가(CPI)", "out": "한 달 전보다 전체 +0.4% (예상 +0.3%) · 근원 +0.3% (예상 +0.2%)", "tone": "예상보다 높음", "qqq": -0.7, "y10": (4.88, 4.98), "note": ""},
    {"date": "2026-11-06", "et": "08:30", "kind": "고용", "title": "10월 고용 보고서", "out": "일자리 16.5만 개 증가 (예상 약 6만 개) · 실업률 4.1%", "tone": "예상보다 강함", "qqq": 1.4, "y10": (4.84, 4.86), "note": ""},
]

UNDATED_EVENTS = [
    {"cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 2026년 실적 발표 2거래일 뒤, 최대 17억 주 해제", "tickers": "ANT", "check": "앞선 다섯 번 합산(최대 약 16억 주)보다 큼. 이후 약 2주 간격으로 최대 4.8억 주씩 다섯 번 더 풀릴 수 있음. 실적 발표일 공지 시 날짜 확인", "source": "락업 일정 정리", "url": "https://blofin.com/academy/education/antx/anthropic-lock-up-expiration-dates"},
]


# ==================== 커스텀 워치리스트 URL 북마크 (st.query_params) ====================
def parse_ticker_list(raw_str: str) -> list[str]:
    tokens = re.split(r"[\s,;]+", raw_str.strip().upper())
    clean = []
    for tok in tokens:
        t = re.sub(r"[^A-Z0-9.\-]", "", tok)
        if t and len(t) <= 10 and t not in clean:
            clean.append(t)
    return clean[:15]


def get_active_watchlist() -> list[str]:
    if "watchlist" not in st.session_state:
        qp_val = ""
        try:
            raw_qp = st.query_params.get("tickers", "")
            qp_val = raw_qp[0] if isinstance(raw_qp, list) else str(raw_qp)
        except Exception:
            qp_val = ""
        parsed = parse_ticker_list(qp_val)
        st.session_state.watchlist = parsed if parsed else list(DEFAULT_TICKERS)
    return list(st.session_state.watchlist)


def update_watchlist(new_tickers: list[str]):
    if not new_tickers:
        new_tickers = list(DEFAULT_TICKERS)
    st.session_state.watchlist = new_tickers
    try:
        if new_tickers == DEFAULT_TICKERS:
            if "tickers" in st.query_params:
                del st.query_params["tickers"]
        else:
            st.query_params["tickers"] = ",".join(new_tickers)
    except Exception:
        pass


# ==================== 비공개 개인 목표가 (Secrets + 비밀번호) ====================
def load_private_plans() -> tuple[dict, str]:
    try:
        if "target_plans" not in st.secrets:
            return {}, ""
        password = str(st.secrets.get("plan_password", "")).strip()
        plans = {str(k).upper(): dict(v) for k, v in dict(st.secrets.get("target_plans", {})).items()}
        return plans, password
    except Exception:
        return {}, ""


def private_plan_for(ticker: str) -> dict | None:
    plans, password = load_private_plans()
    if not plans:
        return None
    if not st.session_state.get("plan_unlocked", False):
        with st.expander("🔒 본인 전용 목표가", expanded=False):
            if len(password) < 8 or password.startswith("여기에"):
                st.caption("Secrets의 plan_password를 8자 이상의 본인 비밀번호로 설정하면 열 수 있습니다.")
                return None
            typed_pw = st.text_input("비밀번호", type="password", key="plan_pw_input")
            if typed_pw:
                if hmac.compare_digest(typed_pw.encode("utf-8"), password.encode("utf-8")):
                    st.session_state.plan_unlocked = True
                    st.rerun()
                st.error("비밀번호가 다릅니다.")
        return None

    c_chk, c_lock = st.columns([3, 1])
    show_it = c_chk.checkbox("🎯 내 목표 매도가 표시", value=True, key="show_private_plan_chk")
    if c_lock.button("🔒 잠그기", use_container_width=True):
        st.session_state.plan_unlocked = False
        st.rerun()
    return plans.get(ticker) if show_it else None


# ==================== 자동으로 고쳐지는 일정표 ====================
CAL_URL = "https://raw.githubusercontent.com/ngm7139-design/option-radar/calendar-data/calendar.json"  # 매일 뉴스를 확인해 고치는 일정 (tools/calendar_guide.md)
BRIEF_URL = CAL_URL.replace("calendar.json", "briefing.json")
CAL_CATS = ("금리·물가", "락업·실적", "정책·이슈", "세금·만기")
CAL_IMPS = ("🔴 최상", "🟠 상", "🟡 중")


def calendar_errors(data: dict) -> list[str]:
    """일정 파일이 앱에서 쓸 수 있는 모양인지 본다. 하나라도 틀리면 앱은 그 파일을 쓰지 않는다."""
    bad = []
    try:
        datetime.strptime(data["checked"], "%Y-%m-%d %H:%M")
        groups = [("일정", data["events"], True), ("날짜 미정", data["undated"], False)]
        for name, rows, dated in groups:
            for e in rows:
                who = f"{name} '{str(e.get('title', '?'))[:30]}'"
                for k, most in (("title", 80), ("tickers", 60), ("check", 260), ("source", 60)):
                    if not isinstance(e.get(k), str) or not e[k].strip() or len(e[k]) > most:
                        bad.append(f"{who}: {k}가 비었거나 {most}자를 넘음")
                if e.get("cat") not in CAL_CATS or e.get("imp") not in CAL_IMPS:
                    bad.append(f"{who}: 분류나 중요도가 정해진 값이 아님")
                if not re.match(r"https?://[^\s\"'<>]+$", str(e.get("url", ""))):
                    bad.append(f"{who}: 출처 주소가 없음")
                if dated:
                    datetime.strptime(e["date"], "%Y-%m-%d")
                    if "et" in e:
                        datetime.strptime(e["et"], "%H:%M")
        if len(data["events"]) < 8:
            bad.append("일정이 8개보다 적음")
        for m in data["results"]:
            datetime.strptime(m["date"], "%Y-%m-%d")
            if not all(isinstance(m[k], str) for k in ("kind", "title", "out", "tone", "note")) or not isinstance(m["qqq"], (int, float)):
                bad.append(f"지난 지표 '{m['title']}': 칸이 틀림")
            if m.get("y10") is not None and len([float(v) for v in m["y10"]]) != 2:
                bad.append(f"지난 지표 '{m['title']}': 10년 금리는 두 값")
        for c in data["log"]:
            if not isinstance(c["at"], str) or not isinstance(c["text"], str):
                bad.append("수정 기록의 칸이 틀림")
    except (KeyError, TypeError, ValueError, AttributeError) as err:
        bad.append(f"읽을 수 없음: {type(err).__name__} {err}")
    return bad


@st.cache_data(ttl=900, show_spinner=False)
def load_auto_calendar() -> dict | None:
    """자동으로 고쳐진 일정표. 못 받거나, 모양이 틀리거나, 코드 안의 일정표보다 오래됐으면 None"""
    try:
        with urllib.request.urlopen(urllib.request.Request(CAL_URL, headers={"User-Agent": "option-radar"}), timeout=6) as resp:
            data = json.loads(resp.read(2_000_000).decode("utf-8"))
    except Exception:
        return None
    return data if not calendar_errors(data) and data["checked"][:10] >= CALENDAR_UPDATED else None


def briefing_errors(b: dict) -> list[str]:
    """마감 브리핑 파일이 화면에 그대로 보여 줄 수 있는 모양인지 본다."""
    bad = []
    try:
        datetime.strptime(b["day"], "%Y-%m-%d")
        datetime.strptime(b["written"], "%Y-%m-%d %H:%M")
        if not isinstance(b["head"], str) or not 5 <= len(b["head"]) <= 90:
            bad.append("head는 5–90자")
        if not isinstance(b["verdict"], str) or not 60 <= len(b["verdict"]) <= 420:
            bad.append("verdict는 60–420자")
        if any(not isinstance(b[k], str) or not 10 <= len(b[k]) <= 160 for k in ("up", "down")):
            bad.append("up, down은 10–160자")
        if not 1 <= len(b["body"]) <= 4 or any(not isinstance(x["name"], str) or not 1 <= len(x["name"]) <= 14 or not isinstance(x["text"], str) or not 10 <= len(x["text"]) <= 260 for x in b["body"]):
            bad.append("body는 1–4개, name은 14자, text는 10–260자까지")
        if len(b["watch"]) > 4 or any(not isinstance(x, str) or not 5 <= len(x) <= 160 for x in b["watch"]):
            bad.append("watch는 4개까지, 160자까지")
        if not 2 <= len(b["sources"]) <= 6 or any(not str(x["title"]).strip() or not re.match(r"https?://[^\s\"'<>]+$", str(x["url"])) for x in b["sources"]):
            bad.append("sources는 2–6개, 제목과 주소가 있어야 함")
    except (KeyError, TypeError, ValueError, AttributeError) as err:
        bad.append(f"읽을 수 없음: {type(err).__name__} {err}")
    return bad


@st.cache_data(ttl=600, show_spinner=False)
def load_auto_briefing() -> dict | None:
    """장 마감 뒤 뉴스를 읽고 쓴 결론. 못 받거나 모양이 틀리면 None"""
    try:
        with urllib.request.urlopen(urllib.request.Request(BRIEF_URL, headers={"User-Agent": "option-radar"}), timeout=6) as resp:
            data = json.loads(resp.read(200_000).decode("utf-8"))
    except Exception:
        return None
    return None if briefing_errors(data) else data


def auto_briefing_html(b: dict) -> str:
    esc = html.escape
    watch = "".join(f'<div style="margin-top:3px;">• {esc(x)}</div>' for x in b["watch"])
    links = "".join(f'<div>📰 <a href="{esc(x["url"])}" target="_blank" rel="noopener" style="color:#7dd3fc; text-decoration:none;">{esc(x["title"])} ↗</a></div>' for x in b["sources"])
    return (
        '<div class="conclusion-box" style="border-left-color:#38bdf8;">'
        f'<div style="font-size:12px; color:#38bdf8; font-weight:700; margin-bottom:4px;">📝 최종 결론 (미국 {int(b["day"][5:7])}/{int(b["day"][8:10])} 장 · AI가 뉴스를 찾아 씀)</div>'
        f'<div style="font-size:17px; font-weight:800; line-height:1.45; margin-bottom:6px;">{esc(b["head"])}</div>'
        f'<div style="line-height:1.65;">{esc(b["verdict"])}</div>'
        f'<div style="margin-top:9px; padding:7px 10px; border-radius:8px; background:#0f172a; font-size:13.5px; line-height:1.6;"><div>🟢 <b>좋아지는 쪽:</b> {esc(b["up"])}</div><div>🔴 <b>나빠지는 쪽:</b> {esc(b["down"])}</div></div>'
        + "".join(f'<div style="margin-top:7px; font-size:13.5px; line-height:1.6;"><b style="color:#7dd3fc;">{esc(x["name"])}</b> {esc(x["text"])}</div>' for x in b["body"])
        + (f'<div style="margin-top:9px; padding-top:6px; border-top:1px solid #334155; font-size:13.5px; line-height:1.55;"><b style="color:#7dd3fc;">👀 다음에 볼 것</b>{watch}</div>' if watch else "")
        + f'<div style="font-size:12px; margin-top:8px; line-height:1.6;">{links}</div>'
        f'<div style="font-size:11px; color:#94a3b8; margin-top:6px;">※ {esc(b["written"][5:].replace("-", "/"))} KST 작성. AI가 쓴 글이라 틀릴 수 있으니 중요한 내용은 기사로 확인하세요.</div></div>')


def calendar_note(data: dict | None) -> str:
    """일정을 마지막으로 확인한 때. 하루 반 넘게 확인하지 못했으면 알린다."""
    if not data:
        return f"⚠️ 자동 일정표를 받지 못해 내장 일정표를 보여 줍니다 ({CALENDAR_UPDATED} 기준)"
    at = datetime.strptime(data["checked"], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    late = (datetime.now(KST) - at).total_seconds() > 36 * 3600
    return ("⚠️ 하루 넘게 새로 확인하지 못했습니다 · " if late else "") + f"뉴스 자동 확인 {at.month}/{at.day} {at:%H:%M}"


# ==================== 구글 시트 CSV 일정 연동 ====================
@st.cache_data(ttl=900, show_spinner=False)
def load_calendar_events() -> tuple[list[dict], list[dict], str]:
    csv_url = ""
    try:
        csv_url = str(st.secrets.get("calendar_csv_url") or st.secrets.get("CALENDAR_CSV_URL") or "").strip()
    except Exception:
        csv_url = ""

    if csv_url:
        try:
            req = urllib.request.Request(csv_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                raw_csv = resp.read().decode("utf-8-sig")
            df = pd.read_csv(io.StringIO(raw_csv))
            required = {"date", "cat", "imp", "title", "tickers", "check"}
            if required.issubset(set(df.columns)):
                dated_out, undated_out = [], []
                for _, row in df.dropna(subset=["title"]).iterrows():
                    raw_d = "" if pd.isna(row.get("date")) else str(row["date"]).strip()
                    item = {
                        "cat": str(row.get("cat", "정책·이슈")).strip(),
                        "imp": str(row.get("imp", "🟠 상")).strip(),
                        "title": str(row["title"]).strip(),
                        "tickers": str(row.get("tickers", "전 종목")).strip(),
                        "check": str(row.get("check", "")).strip(),
                        "source": str(row.get("source", "Google Sheet")).strip() if pd.notna(row.get("source")) else "Google Sheet",
                        "url": str(row.get("url", "")).strip() if pd.notna(row.get("url")) else "",
                        **({"et": str(row["et"]).strip()[:5]} if pd.notna(row.get("et")) and str(row.get("et")).strip() else {}),
                    }
                    if not raw_d or raw_d in ("미정", "날짜 미정", "TBD"):
                        undated_out.append(item)
                    else:
                        d_str = raw_d[:10]
                        dated_out.append({**item, "date": datetime.strptime(d_str, "%Y-%m-%d").date().isoformat()})
                if dated_out or undated_out:
                    return dated_out, undated_out, "구글 시트 실시간 연동"
        except Exception:
            pass
    auto = load_auto_calendar()
    return (auto["events"], auto["undated"], calendar_note(auto)) if auto else (EVENT_CALENDAR, UNDATED_EVENTS, calendar_note(None))


# ==================== FRED 3단 신용 스프레드 수집 + 정밀 진단 엔진 ====================
# FRED는 2026-12-18 무렵부터 키 없는 CSV 자동 다운로드(fredgraph.csv)를 403으로 막는다.
# 그래서 프로그램용 공식 통로(API)와 무료 키를 쓴다. 키는 Streamlit Secrets의 fred_api_key에만 넣는다.
FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"
FRED_KEY_PAGE = "https://fredaccount.stlouisfed.org/apikeys"
FRED_NOTICE = "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis."
FRED_TIMEOUT_SEC = 6
FRED_RETRY_SEC = 60  # 실패 직후 이 시간 동안은 다시 묻지 않는다 (누를 때마다 화면이 느려지는 것 방지)
FRED_KEY_PROBLEMS = ("no_key", "placeholder", "bad_key")


class FredError(Exception):
    """FRED 조회 실패. code = 실패 이유, rows = 그래도 받은 지표. 키 값은 절대 담지 않는다."""

    def __init__(self, code: str, rows: dict | None = None):
        super().__init__(code)
        self.code = code
        self.rows = rows or {}


def find_secret(wanted: str) -> str:
    """Secrets에서 이름으로 값을 찾는다. 맨 아래([target_plans...] 밑)에 붙여넣었어도 찾는다."""
    def find(node) -> str:
        children = []
        for name, value in node.items():
            if hasattr(value, "items"):
                children.append(value)
            elif str(name).strip().lower() == wanted and str(value).strip():
                return str(value).strip()
        for child in children:
            hit = find(child)
            if hit:
                return hit
        return ""

    try:
        return find(st.secrets)
    except Exception:
        return ""


def get_fred_api_key() -> str:
    return find_secret("fred_api_key")


def fred_reason_text(code: str, key_len: int = 0) -> str:
    return {
        "no_key": "FRED 무료 키가 아직 없습니다. FRED가 2026년 12월 18일 무렵부터 키 없는 자동 접속을 막아, 키를 한 번 넣어야 숫자가 나옵니다.",
        "placeholder": "키 자리에 안내 문구가 그대로 들어 있습니다. 발급받은 32자 키로 바꿔 주세요.",
        "bad_key": f"FRED가 이 키를 등록된 키로 인정하지 않았습니다. 지금 넣은 키는 {key_len}자입니다 (정상은 영어 소문자·숫자 32자).",
        "rate": "FRED가 요청이 많다며 잠시 막았습니다. 1–2분 뒤 새로고침해 주세요.",
        "blocked": "FRED가 이 서버의 접속을 거부했습니다 (403).",
        "server": "FRED 서버에 일시 오류가 있습니다. 잠시 뒤 새로고침해 주세요.",
        "network": "FRED 서버에 연결하지 못했습니다 (응답 지연 또는 끊김). 잠시 뒤 새로고침해 주세요.",
        "format": "FRED가 예상과 다른 내용으로 답했습니다.",
    }.get(code, "")


def _fred_fetch_one(series: str, api_key: str) -> list[tuple[str, float]]:
    """공식 API에서 최근 관측치를 (날짜, bp)로 받아 오래된 날짜부터 돌려준다. 실패하면 FredError."""
    query = urllib.parse.urlencode({
        "series_id": series,
        "api_key": api_key,
        "file_type": "json",
        "sort_order": "desc",
        "limit": 130,
    })
    code = "network"
    for attempt in range(2):
        started = time.monotonic()
        try:
            with urllib.request.urlopen(f"{FRED_API_URL}?{query}", timeout=FRED_TIMEOUT_SEC) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            rows = []
            for ob in payload["observations"]:
                raw_txt = str(ob.get("value", "")).strip()
                if raw_txt in ("", "."):  # 휴일처럼 값이 없는 날
                    continue
                raw_v = float(raw_txt)
                rows.append((str(ob["date"]), raw_v * 100.0 if raw_v < 50.0 else raw_v))
            if rows:
                return sorted(rows)
            code = "format"
        except urllib.error.HTTPError as e:
            try:
                msg = str(json.loads(e.read().decode("utf-8", "replace")).get("error_message", ""))
            except Exception:
                msg = ""
            if e.code == 400:
                code = "bad_key" if "api_key" in msg else "format"
            else:
                code = {403: "blocked", 429: "rate"}.get(e.code, "server")
            if e.code in (400, 403, 429):
                break
        except (ValueError, KeyError, TypeError, AttributeError):
            code = "format"
        except Exception:
            code = "network"
        if attempt == 0:
            if time.monotonic() - started > 3:
                break
            time.sleep(0.5)
    raise FredError(code)


@st.cache_data(ttl=3600, show_spinner=False)
def _fred_load_all(_api_key: str) -> dict:
    """세 지표를 동시에 받는다. 하나라도 실패하면 예외를 던져서, 실패가 1시간 동안 저장되지 않게 한다."""
    with ThreadPoolExecutor(max_workers=len(FRED_CREDIT_SPECS)) as pool:
        jobs = {spec["series"]: pool.submit(_fred_fetch_one, spec["series"], _api_key) for spec in FRED_CREDIT_SPECS}
    rows, codes = {}, []
    for series, job in jobs.items():
        try:
            rows[series] = job.result()
        except FredError as e:
            codes.append(e.code)
    if codes:
        raise FredError(codes[0], rows)
    return rows


@st.cache_resource(show_spinner=False)
def _fred_memory() -> dict:
    """마지막으로 받은 값과 직전 실패를 기억한다 (새로고침해도 유지, 앱이 재시작되면 초기화)."""
    return {"good": {}, "good_at": 0.0, "fail_code": "", "fail_rows": {}, "fail_key": None, "fail_at": 0.0}


def fetch_fred_credit_spreads() -> tuple[list[dict], pd.DataFrame, dict]:
    """
    FRED 공식 API에서 HY(전체) · Single-B(중위권 방화벽) · CCC(최하위 한계기업) 수집.
    최신 수치, 전일 대비, 1개월(약 20거래일) 대비, 장기 평균 대비, 최근 90거래일 시계열,
    그리고 연결 상태(실패 이유 · 이전 값으로 채운 항목)를 반환.
    """
    api_key = get_fred_api_key()
    memo = _fred_memory()
    rows, code = {}, ""
    if not api_key:
        code = "no_key"
    elif not api_key.isascii():
        code = "placeholder"
    elif memo["fail_code"] and memo["fail_key"] == hash(api_key) and time.time() - memo["fail_at"] < FRED_RETRY_SEC:
        rows, code = dict(memo["fail_rows"]), memo["fail_code"]
    else:
        try:
            rows = dict(_fred_load_all(api_key))
            memo.update(fail_code="", good_at=time.time())
        except FredError as e:
            rows, code = dict(e.rows), e.code
            memo.update(fail_code=code, fail_rows=dict(rows), fail_key=hash(api_key), fail_at=time.time())
    memo["good"].update(rows)

    stale = []
    if code and code not in FRED_KEY_PROBLEMS:
        for spec in FRED_CREDIT_SPECS:
            if spec["series"] not in rows and spec["series"] in memo["good"]:
                rows[spec["series"]] = memo["good"][spec["series"]]
                stale.append(spec["label"])
    info = {"code": code, "why": fred_reason_text(code, len(api_key)), "stale": stale}

    out = []
    hist_frames = []
    for spec in FRED_CREDIT_SPECS:
        valid = rows.get(spec["series"])
        base = {
            "key": spec["key"],
            "series": spec["series"],
            "label": spec["label"],
            "role": spec["role"],
            "lt_avg": spec["lt_avg"],
            "rule": spec["rule"],
            "is_fred": True,
        }
        if not valid:
            out.append({**base, "ok": False, "status": "⚪ 확인 못함", "level": 0})
            continue

        last_date, bp_val = valid[-1]
        bp_prev = valid[-2][1] if len(valid) >= 2 else bp_val
        bp_1m = valid[-21][1] if len(valid) >= 21 else valid[0][1]
        bp_diff_1m = bp_val - bp_1m
        if bp_val >= spec["danger"]:
            status, level = "🔴 위험", 2
        elif bp_val >= spec["warn"]:
            status, level = "🟠 경계", 1
        else:
            status, level = "🟢 안정", 0
        out.append({
            **base,
            "ok": True,
            "val": bp_val,
            "val_str": f"{bp_val:,.0f}bp",
            "chg_str": f"{bp_val - bp_prev:+.0f}bp",
            "chg_1m": bp_diff_1m,
            "chg_1m_str": f"{bp_diff_1m:+.0f}bp",
            "vs_avg": bp_val - spec["lt_avg"],
            "status": status,
            "level": level,
            "last_date": last_date,
        })
        hist_frames.append(pd.DataFrame(valid[-90:], columns=["date", spec["key"]]))

    merged = pd.DataFrame()
    for df_s in hist_frames:
        merged = df_s if merged.empty else pd.merge(merged, df_s, on="date", how="outer")
    if not merged.empty:
        merged = merged.sort_values("date").reset_index(drop=True)
    return out, merged, info


def analyze_credit_spreads(credits: list[dict], spx_chg: float | None = None, us10y_val: float | None = None, us10y_chg: float | None = None, fred_why: str = "") -> dict:
    """
    단순 수치 나열을 넘어 3단 방화벽(HY -> Single-B -> CCC) 기반 신용 국면 정밀 진단 생성.
    """
    cmap = {c["key"]: c for c in credits if c.get("ok")}
    hy = cmap.get("HY_OAS")
    sb = cmap.get("B_OAS")
    ccc = cmap.get("CCC_OAS")

    if not hy and not ccc:
        return {
            "ok": False,
            "regime": "⚪ 신용 데이터 확인 못함",
            "level": 0,
            "headline": "FRED 공식 신용 스프레드 데이터를 불러오지 못해 신용 국면 진단을 보류했습니다.",
            "firewall_txt": f"**이유:** {fred_why}" if fred_why else "잠시 후 상단 [새로고침]을 눌러 다시 확인하세요.",
            "trend_txt": "",
            "divergence_txt": "",
            "action_txt": "신용 데이터 확인 전까지 레버리지·고위험 채무 기업 추격 매수 자제.",
            "gap_bp": None,
        }

    hy_v = hy["val"] if hy else None
    sb_v = sb["val"] if sb else None
    ccc_v = ccc["val"] if ccc else None
    gap_bp = (ccc_v - hy_v) if (ccc_v is not None and hy_v is not None) else None
    hy_1m = hy["chg_1m"] if hy else 0.0
    ccc_1m = ccc["chg_1m"] if ccc else 0.0

    system_contagion = (
        (hy_v is not None and hy_v >= 450.0)
        or (sb_v is not None and sb_v >= 550.0)
        or (hy_v is not None and hy_v >= 400.0 and hy_1m >= 50.0)
    )
    ccc_extreme = (ccc_v is not None and ccc_v >= 1500.0)
    k_shape_stress = (
        (hy_v is not None and hy_v >= 350.0)
        or (ccc_v is not None and ccc_v >= 1200.0)
        or (sb_v is not None and sb_v >= 430.0)
    )

    not_got = [c["label"] for c in credits if not c.get("ok")]
    if not_got and not system_contagion and not ccc_extreme:
        got_txt = " · ".join(f"{c['label']} **{c['val_str']}** ({c['status']})" for c in credits if c.get("ok"))
        return {
            "ok": False,
            "regime": "⚪ 일부만 받아 국면 판단 보류",
            "level": 0,
            "headline": f"받은 값: {got_txt}. {', '.join(not_got)} 값이 없어 전체 신용 국면은 판단하지 않았습니다.",
            "firewall_txt": f"**이유:** {fred_why}" if fred_why else "",
            "trend_txt": "",
            "divergence_txt": "",
            "action_txt": "빠진 값까지 확인한 뒤 판단하세요.",
            "gap_bp": gap_bp,
            "last_date": next((c["last_date"] for c in credits if c.get("ok")), ""),
        }

    if system_contagion:
        regime = "🔴 전이 경보 (중위권·시스템 확산)"
        level = 2
        headline = (
            f"미국 하이일드 전체(HY {hy_v:,.0f}bp) 또는 중위권(Single-B {sb_v:,.0f}bp)까지 위험선에 올라서며, "
            f"한계기업의 자금난이 미국 기업 신용 전반으로 번지는 단계입니다."
            if (hy_v is not None and sb_v is not None)
            else "신용 스프레드가 위험 구간에 진입해 기업 전반의 자금 조달 부담이 커진 상태입니다."
        )
        firewall_txt = "🛡️ **방화벽 뚫림 주의:** 최하위(CCC)에 머물던 부실 우려가 중위권 기업 채권으로 전이되고 있습니다."
        action_txt = "**방어 모드 고정:** 위험자산 하한 유지, 레버리지·고부채 기업 배제, 현금·초단기 국채 버퍼 최우선 확보."
    elif ccc_extreme:
        regime = "🔴 최하위 한계기업 경색 (CCC 위험)"
        level = 2
        hy_s = f"HY {hy_v:,.0f}bp" if hy_v is not None else "HY 확인 중"
        sb_s = f", Single-B {sb_v:,.0f}bp" if sb_v is not None else ""
        headline = (
            f"최하위 신용(CCC {ccc_v:,.0f}bp)이 위험선(1,500bp)을 넘어섰습니다. "
            f"우량·중위권 방화벽({hy_s}{sb_s})이 버티는지 매일 점검해야 합니다."
        )
        firewall_txt = (
            f"🛡️ **방화벽 압박 극대화:** 최하위 부실·고차입 영역(네오클라우드·중소형 한계기업)이 크게 흔들리며 "
            f"CCC–HY 격차가 **{gap_bp:,.0f}bp**까지 벌어졌습니다."
            if gap_bp is not None else "🛡️ 최하위 등급 스트레스가 극심합니다."
        )
        action_txt = "**경계 강화:** 빚이 많거나 자체 현금흐름(FCF)이 적자인 성장주 비중 축소, 현금 버퍼 40–50% 유지."
    elif k_shape_stress:
        regime = "🟠 K자형 양극화 · 국지 경색 (경계)"
        level = 1
        hy_part = (
            f"전체 하이일드(HY {hy_v:,.0f}bp)는 장기 평균(514bp) 아래지만, "
            if (hy_v is not None and hy_v < 514.0)
            else (f"전체 하이일드(HY {hy_v:,.0f}bp)가 경계 구간이며, " if hy_v is not None else "")
        )
        ccc_part = (
            f"최하위(CCC {ccc_v:,.0f}bp)는 장기 평균(1,099bp)을 크게 웃도는 상태입니다."
            if (ccc_v is not None and ccc_v > 1099.0)
            else "최하위 신용 부담이 남아 있습니다."
        )
        headline = (
            f"{hy_part}{ccc_part} 즉, **미국 우량·중위권 전반이 무너지는 시스템 위기는 아직 아니며**, "
            f"고금리가 차입 의존 네오클라우드·한계 차입자·중소기업에 선택적으로 타격을 주는 **K자형 긴축** 구간입니다."
        )
        if gap_bp is not None and sb_v is not None:
            firewall_txt = (
                f"🛡️ **중위권 방화벽 작동 중:** CCC–HY 격차가 **{gap_bp:,.0f}bp**로 크게 벌어졌지만, "
                f"중간 다리인 Single-B(**{sb_v:,.0f}bp**)가 550bp 아래에서 전이를 막고 있습니다."
            )
        elif gap_bp is not None:
            firewall_txt = f"🛡️ **국지 스트레스:** CCC–HY 격차가 **{gap_bp:,.0f}bp**로 최하위 기업에 압박이 집중돼 있습니다."
        else:
            firewall_txt = "🛡️ 전체 시장은 버티고 있으나 취약 차입자 중심으로 스트레스가 쌓여 있습니다."
        action_txt = "**선별 대응:** 현금 버퍼를 유지하면서 자체 현금흐름이 탄탄한 1군 자산 중심으로 대응하고, 차입 의존 2군 종목 추격 금지."
    else:
        regime = "🟢 신용 시장 안정 (전이 차단)"
        level = 0
        hy_s = f"HY {hy_v:,.0f}bp" if hy_v is not None else ""
        ccc_s = f"CCC {ccc_v:,.0f}bp" if ccc_v is not None else ""
        headline = (
            f"전체 하이일드({hy_s})와 최하위({ccc_s}) 모두 안정 기준선(350bp / 1,200bp) 아래에 머물러 있어, "
            f"채권시장이 기업 부도·신용 경색 위험을 낮게 보고 있습니다."
        )
        firewall_txt = "🛡️ **전 구간 양호:** 우량·중위권·최하위 기업 모두 자금 조달 환경이 안정적입니다."
        action_txt = "**분할 재투입 우호:** 실적 추정치(EPS)와 주가 지지선이 확인되면 대기 현금을 단계적으로 투입하기 좋은 신용 환경입니다."

    trend_parts = []
    if hy:
        dir_hy = "확대(악화)" if hy_1m >= 15 else ("축소(진정)" if hy_1m <= -15 else "횡보")
        trend_parts.append(f"HY 1개월 **{hy['chg_1m_str']}** ({dir_hy})")
    if sb:
        trend_parts.append(f"Single-B **{sb['chg_1m_str']}**")
    if ccc:
        dir_ccc = "확대(악화)" if ccc_1m >= 40 else ("축소(진정)" if ccc_1m <= -40 else "고착/횡보")
        trend_parts.append(f"CCC **{ccc['chg_1m_str']}** ({dir_ccc})")
    if not_got:
        trend_parts.append(f"⚪ 못 받은 항목: {', '.join(not_got)}")
    trend_txt = " · ".join(trend_parts)

    div_notes = []
    if spx_chg is not None and spx_chg > 0.3 and level >= 1 and (hy_1m > 10 or ccc_1m > 30):
        div_notes.append("주가는 반등했지만 채권시장 신용 스프레드는 최근 1개월간 오히려 벌어져 있어, 채권시장은 아직 경계심을 풀지 않았습니다.")
    if us10y_val is not None and us10y_chg is not None and us10y_chg < -0.5 and level >= 1 and hy and hy["val"] >= 350:
        div_notes.append("안전 자산인 미국 10년 국채금리가 내려와도 기업 신용 스프레드가 높게 유지된다면, 투자자들이 위험 자산 대신 국채로 피신하는 신호로 읽어야 합니다.")
    if level >= 1 and us10y_val is not None and us10y_val >= 4.90:
        div_notes.append(f"기준선 역할을 하는 미 10년 국채금리({us10y_val:.2f}%) 자체가 높은 상태에서 스프레드까지 얹혀, 한계기업의 실제 차환 금리 부담이 극대화돼 있습니다.")
    divergence_txt = " ".join(div_notes)

    return {
        "ok": True,
        "regime": regime,
        "level": level,
        "headline": headline,
        "firewall_txt": firewall_txt,
        "trend_txt": trend_txt,
        "divergence_txt": divergence_txt,
        "action_txt": action_txt,
        "gap_bp": gap_bp,
        "last_date": hy["last_date"] if hy else (ccc["last_date"] if ccc else ""),
    }


def build_credit_trend_chart(hist_df: pd.DataFrame):
    """최근 90거래일 HY·Single-B(좌축) vs CCC(우축) 이중축 추세 차트"""
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    if "HY_OAS" in hist_df.columns:
        fig.add_trace(
            go.Scatter(x=hist_df["date"], y=hist_df["HY_OAS"], name="HY 전체 (좌축)", line=dict(color="#38bdf8", width=2.5)),
            secondary_y=False,
        )
    if "B_OAS" in hist_df.columns:
        fig.add_trace(
            go.Scatter(x=hist_df["date"], y=hist_df["B_OAS"], name="Single-B 방화벽 (좌축)", line=dict(color="#f59e0b", width=2, dash="dot")),
            secondary_y=False,
        )
    if "CCC_OAS" in hist_df.columns:
        fig.add_trace(
            go.Scatter(x=hist_df["date"], y=hist_df["CCC_OAS"], name="CCC 최하위 (우축)", line=dict(color="#ef4444", width=2.5)),
            secondary_y=True,
        )

    fig.add_hline(y=450, line_dash="dash", line_color="rgba(56,189,248,0.5)", annotation_text="HY 위험 450bp", secondary_y=False)
    fig.update_layout(
        title="최근 90거래일 신용 스프레드 추이",
        height=350,
        margin=dict(l=10, r=10, t=42, b=15),
        legend=dict(orientation="h", y=-0.24, yanchor="top"),
        template="plotly_dark",
        dragmode=False,
    )
    fig.update_yaxes(title_text="HY / Single-B (bp)", tickformat=",.0f", secondary_y=False)
    fig.update_yaxes(title_text="CCC (bp)", tickformat=",.0f", secondary_y=True)
    return fig


# ==================== 공용 스타일 ====================
def inject_custom_css():
    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.0rem; padding-bottom: 2.5rem; }
        .meta-strip {
            background: #0f172a; border: 1px solid #334155; border-radius: 10px;
            padding: 8px 12px; font-size: 12px; color: #cbd5e1;
            line-height: 1.55; margin-bottom: 8px; word-break: keep-all;
        }
        .meta-badge-warn {
            display: inline-block; background: rgba(245, 158, 11, 0.2);
            color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.5);
            border-radius: 6px; padding: 1px 6px; font-weight: 600; font-size: 11px;
        }
        .meta-badge-ok {
            display: inline-block; background: rgba(34, 197, 94, 0.18);
            color: #4ade80; border: 1px solid rgba(34, 197, 94, 0.45);
            border-radius: 6px; padding: 1px 6px; font-weight: 600; font-size: 11px;
        }
        .meta-badge-bad {
            display: inline-block; background: rgba(239, 68, 68, 0.2);
            color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.6);
            border-radius: 6px; padding: 1px 6px; font-weight: 600; font-size: 11px;
        }
        .meta-badge-hit {
            display: inline-block; background: rgba(56, 189, 248, 0.22);
            color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.6);
            border-radius: 6px; padding: 1px 6px; font-weight: 700; font-size: 11px;
        }
        .top-signal-bar {
            border-radius: 10px; padding: 9px 12px; margin-bottom: 8px;
            font-size: 13px; line-height: 1.5; word-break: keep-all; color: #f8fafc;
        }
        .conclusion-box {
            background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
            border: 1px solid #38bdf8; border-left: 5px solid #38bdf8;
            border-radius: 12px; padding: 14px 16px; margin-bottom: 12px;
            color: #f8fafc; font-size: 14.5px; line-height: 1.65;
            word-break: keep-all; overflow-wrap: break-word; white-space: normal;
        }
        .credit-box {
            background: #0f172a; border: 1px solid #334155; border-radius: 12px;
            padding: 13px 15px; margin: 10px 0 12px 0; color: #f8fafc;
            font-size: 13.5px; line-height: 1.6; word-break: keep-all;
        }
        .stock-card {
            background: #0f172a; border: 1px solid #334155; border-radius: 12px;
            padding: 12px 14px; margin-bottom: 10px; color: #f8fafc;
            word-break: keep-all;
        }
        .stock-card-head {
            display: flex; justify-content: space-between; align-items: center;
            flex-wrap: wrap; gap: 6px; margin-bottom: 8px;
        }
        .stock-grid {
            display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 6px 10px; font-size: 12.5px; color: #cbd5e1;
        }
        .stock-grid-3 {
            display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 6px 8px; font-size: 12px; color: #cbd5e1;
        }
        .stock-cell {
            background: #1e293b; border-radius: 8px; padding: 6px 8px;
        }
        .stock-cell-label { font-size: 11px; color: #94a3b8; display: block; margin-bottom: 2px; }
        .stock-cell-val { font-size: 13px; color: #f8fafc; font-weight: 600; }
        .macro-grid {
            display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 8px; margin-bottom: 8px;
        }
        .macro-card {
            background: #0f172a; border-radius: 10px; padding: 9px 11px; color: #f8fafc;
        }
        .gauge-wrap {
            background: #0f172a; border: 1px solid #334155; border-radius: 12px;
            padding: 14px 14px 10px 14px; margin: 10px 0 12px 0; color: #f8fafc;
        }
        .gauge-title {
            font-size: 13.5px; font-weight: 700; color: #e2e8f0; margin-bottom: 10px;
            display: flex; justify-content: space-between; flex-wrap: wrap; gap: 4px;
        }
        .gauge-row { margin-bottom: 16px; }
        .gauge-row:last-child { margin-bottom: 4px; }
        .gauge-head {
            display: flex; justify-content: space-between; align-items: center;
            font-size: 12px; color: #cbd5e1; margin-bottom: 24px; flex-wrap: wrap; gap: 4px;
        }
        .gauge-track {
            position: relative; height: 14px; background: #1e293b;
            border-radius: 999px; border: 1px solid #334155; margin-bottom: 10px;
        }
        .gauge-box { position: absolute; top: 0; bottom: 0; border-radius: 999px; }
        .gauge-dot {
            position: absolute; top: 50%; transform: translate(-50%, -50%);
            width: 12px; height: 12px; border-radius: 50%; border: 2px solid #0f172a;
        }
        .gauge-alert {
            position: absolute; top: -3px; bottom: -3px; width: 3px;
            transform: translateX(-50%); background: #f59e0b; border-radius: 2px;
        }
        .gauge-spot-pin {
            position: absolute; top: -4px; bottom: -4px; width: 4px;
            transform: translateX(-50%); background: #f8fafc;
            border-radius: 2px; box-shadow: 0 0 8px rgba(248, 250, 252, 0.9);
        }
        .gauge-spot-tag {
            position: absolute; top: -24px; transform: translateX(-50%);
            background: #f8fafc; color: #0f172a; font-size: 11px; font-weight: 700;
            padding: 1px 6px; border-radius: 999px; white-space: nowrap;
        }
        .gauge-pills { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
        .gpill {
            font-size: 11.5px; padding: 3px 8px; border-radius: 8px;
            background: #1e293b; color: #e2e8f0; border: 1px solid #334155;
        }
        .earn-tag {
            display: inline-block; font-size: 11px; font-weight: 700; color: #fcd34d;
            background: rgba(251, 191, 36, 0.12); border: 1px solid rgba(251, 191, 36, 0.45);
            border-radius: 6px; padding: 1px 6px; margin-top: 3px;
        }
        .lock-tag {
            display: inline-block; font-size: 11px; font-weight: 700; color: #c4b5fd;
            background: rgba(139, 92, 246, 0.14); border: 1px solid rgba(139, 92, 246, 0.5);
            border-radius: 6px; padding: 1px 6px; margin-top: 3px;
        }
        details.more-box { margin-top: 8px; border-top: 1px dashed #334155; padding-top: 6px; }
        details.more-box > summary {
            cursor: pointer; font-size: 12px; color: #94a3b8; font-weight: 700; list-style: none; padding: 2px 0;
        }
        details.more-box > summary::-webkit-details-marker { display: none; }
        details.more-box > summary::before { content: "▸ "; }
        details.more-box[open] > summary::before { content: "▾ "; }
        details.more-box[open] > summary { margin-bottom: 6px; }
        .top-notice {
            font-size: 12px; color: #cbd5e1; background: #0f172a; border: 1px solid #334155;
            border-left: 3px solid #fbbf24; border-radius: 8px; padding: 7px 10px; margin: 2px 0 8px 0; line-height: 1.5;
            word-break: keep-all;
        }
        .cal-card {
            background: #0f172a; border: 1px solid #334155; border-radius: 11px;
            padding: 11px 13px; margin-bottom: 9px; color: #f8fafc;
            word-break: keep-all;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def md_bold_to_html(text: str) -> str:
    esc = html.escape(text)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)


# ==================== 안전한 1회 일괄 가격·고가·이평선 조회 ====================
def _extract_col_series(raw_df: pd.DataFrame, sym: str, col_name: str = "Close") -> pd.Series:
    if raw_df is None or raw_df.empty:
        return pd.Series(dtype=float)
    try:
        if isinstance(raw_df.columns, pd.MultiIndex):
            lvl0 = raw_df.columns.get_level_values(0)
            if sym in lvl0:
                sub = raw_df[sym]
                if isinstance(sub, pd.DataFrame) and col_name in sub.columns:
                    return pd.to_numeric(sub[col_name], errors="coerce").dropna()
            if col_name in lvl0:
                sub = raw_df[col_name]
                if isinstance(sub, pd.DataFrame) and sym in sub.columns:
                    return pd.to_numeric(sub[sym], errors="coerce").dropna()
        elif col_name in raw_df.columns:
            return pd.to_numeric(raw_df[col_name], errors="coerce").dropna()
    except Exception:
        pass
    return pd.Series(dtype=float)


def compute_hv20(closes: pd.Series) -> float | None:
    closes = closes.dropna()
    if len(closes) < 6:
        return None
    log_ret = np.log(closes / closes.shift(1)).dropna().tail(20)
    if len(log_ret) < 5:
        return None
    return float(log_ret.std(ddof=1) * math.sqrt(252.0) * 100.0)


# ==================== 공용 저장소 · 요청 절약 · 막히면 쉬기 ====================
# 예전 방식: 종목마다 따로 묻고(처음 열 때 약 80회), 기기마다·15분마다 다시 묻고, 막혀도 계속 두드렸다.
# 지금 방식: 20종목을 한 번에 묻고, 받은 값은 모든 기기가 함께 쓰고, 막히면 바로 멈춘 뒤 다른 곳으로 넘어간다.
PRICE_TTL_SEC = 600       # 시세를 다시 묻는 간격 (야후 시세 자체가 15분 지연)
PRICE_RETRY_SEC = 60      # 새로고침을 연달아 눌러도 1분에 한 번만
PRICE_KEEP_SEC = 3600     # 장중에 조회가 막히면 이 시간까지만 이전 시세를 보여 준다
OPTION_TTL_SEC = 1800     # 장중에 옵션을 다시 받을 수 있는 간격
YAHOO_REST_SEC = 600      # 야후가 막으면 쉬는 시간
OCC_REST_SEC = 1800       # OCC가 막으면 쉬는 시간
OCC_RETRY_SEC = 1800      # OCC 값인 목록 종목을 야후에 다시 묻는 간격
PILE_NEAR = 5             # 만기별 콜·풋 표: 가까운 만기를 날짜순으로 몇 개까지
PILE_FAR = 3              # 그 뒤로 많이 쌓인 만기 몇 개
PILE_MAX_DTE = 200        # 이 날수 안의 만기만 본다
OCC_RETRY_MAX = 3         # 업데이트 한 번마다 종목당 다시 묻는 횟수
OPTION_KEEP_DAYS = 5      # 이전 스캔값을 보여 줄 수 있는 최대 기간
SPARK_URL = "https://query1.finance.yahoo.com/v7/finance/spark"
OCC_URL = "https://marketdata.theocc.com/series-search"  # OCC가 스크립트용으로 안내하는 주소 (Batch Processing)
SNAP_URL = "https://raw.githubusercontent.com/ngm7139-design/option-radar/option-data/latest.json.gz"  # GitHub가 하루 2번 받아 저장해 둔 옵션 (tools/collect_options.py)
SNAP_TRY_SEC = 300        # 새 저장값이 아직 없을 때 다시 확인하는 간격

try:
    US_TZ = ZoneInfo("America/New_York")
except Exception:
    US_TZ = timezone(timedelta(hours=-5))

US_HOLIDAYS = {
    "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}
US_HALF_DAYS = {"2026-12-24", "2027-11-26"}  # 미국 동부 13:00에 끝나는 날


@st.cache_resource(show_spinner=False)
def _market_store() -> dict:
    """이 앱을 여는 모든 기기·탭이 함께 쓰는 기억 장소. 앱이 재시작되면 비워진다.
    이 함수의 글자가 바뀌면 새 기억 장소가 생긴다. 옵션표의 형식을 바꿀 때는 아래 form을 1 올려 옛 값이 섞이지 않게 한다."""
    return {
        "form": 2,  # 2 = v10.8부터 옵션표에 호가·체결가가 함께 들어간다
        "px_lock": threading.RLock(), "opt_lock": threading.RLock(),
        "px": {}, "opt": {}, "exp": {}, "chain": {}, "occ": {}, "iv": {}, "fail": {}, "rest": {}, "again": {},
        "snap": {"tried": 0.0, "data": None},
        "earn_lock": threading.RLock(), "earn": {}, "cik": {}, "est": {}, "ig": {}, "guide": {},
        "news_lock": threading.Lock(), "news": {},
        "count": {"yahoo": 0, "occ": 0, "sec": 0, "news": 0},
    }


def _resting(who: str) -> float:
    """막혀서 쉬는 중이면 다시 물어볼 시각, 아니면 0."""
    until = _market_store()["rest"].get(who, 0.0)
    return until if until > time.time() else 0.0


def _rest(who: str, sec: float):
    _market_store()["rest"][who] = time.time() + sec


def _count(who: str, n: int = 1):
    _market_store()["count"][who] += n


def _is_us_trading_day(d) -> bool:
    return d.weekday() < 5 and d.isoformat() not in US_HOLIDAYS


def us_market_open(now: datetime | None = None) -> bool:
    """정규장 시간인지 (15분 지연분을 더해 9:30–16:20)."""
    now = now or datetime.now(US_TZ)
    return _is_us_trading_day(now.date()) and 570 <= now.hour * 60 + now.minute < 980


# 옵션 자동 업데이트는 거래일마다 2번. 미국 동부 시간이라 서머타임은 저절로 맞춰진다.
# 10:15 = 15분 지연을 빼면 10:00 시세 (개장 직후 30분은 호가가 넓고 변동성이 튄다) · 16:35 = 16:15까지 거래되는 ETF 옵션의 마감값.
UPDATE_MARKS = ((10, 15, "장 시작 45분 후"), (16, 35, "장 마감 후"))
PRICE_CLOSE_MARK = (16, 20, "주가 마감")  # 주가는 16:00에 끝나므로 지연분만 더한다


def last_data_change(now: datetime | None = None, close_only: bool = False) -> float:
    """가장 최근에 지나간 옵션 업데이트 시각. close_only면 주가가 마감된 시각."""
    now = now or datetime.now(US_TZ)
    for back in range(12):
        d = now.date() - timedelta(days=back)
        if not _is_us_trading_day(d):
            continue
        for hh, mm, _ in reversed((PRICE_CLOSE_MARK,) if close_only else UPDATE_MARKS):
            t = datetime(d.year, d.month, d.day, hh, mm, tzinfo=US_TZ)
            if t <= now:
                return t.timestamp()
    return 0.0


def next_data_change(now: datetime | None = None) -> tuple[float, str]:
    """다음 업데이트 시각과 이름."""
    now = now or datetime.now(US_TZ)
    for ahead in range(12):
        d = now.date() + timedelta(days=ahead)
        if not _is_us_trading_day(d):
            continue
        for hh, mm, name in UPDATE_MARKS:
            t = datetime(d.year, d.month, d.day, hh, mm, tzinfo=US_TZ)
            if t > now:
                return t.timestamp(), name
    return 0.0, ""


def mark_kst(i: int) -> str:
    """업데이트 시각을 한국 시간으로 (서머타임이면 1시간 빨라진다)."""
    hh, mm, _ = UPDATE_MARKS[i]
    return datetime.now(US_TZ).replace(hour=hh, minute=mm).astimezone(KST).strftime("%H:%M")


def kst_text(ts: float, fmt: str = "%m/%d %H:%M KST") -> str:
    return datetime.fromtimestamp(ts, KST).strftime(fmt)


def norm_symbol(raw: str) -> str:
    """$NVDA → NVDA, brk.b → BRK-B (야후 표기)."""
    s = re.sub(r"[^A-Z0-9.\-^=]", "", str(raw).strip().upper())
    return re.sub(r"^([A-Z]{1,5})\.([A-Z])$", r"\1-\2", s)


def _price_row(sym: str, closes: pd.Series, day_high: float | None, ts: float) -> dict:
    spot = float(closes.iloc[-1])
    prev = float(closes.iloc[-2]) if len(closes) >= 2 else spot
    n = len(closes)
    over5_streak = 0
    if sym == "^TNX":
        scaled = closes / 10.0 if spot > 20.0 else closes
        for v in reversed(scaled.values):
            if v >= 5.0:
                over5_streak += 1
            else:
                break
    return {
        "spot": spot,
        "prev": prev,
        "day_high": float(day_high) if day_high else spot,
        "chg_pct": ((spot - prev) / prev * 100.0) if prev else 0.0,
        "hv20": compute_hv20(closes),
        "bars": n,
        "sma20": float(closes.tail(20).mean()) if n >= 20 else None,
        "sma50": float(closes.tail(50).mean()) if n >= 50 else None,
        "sma200": float(closes.tail(200).mean()) if n >= 200 else None,
        "prev_sma50": float(closes.iloc[:-1].tail(50).mean()) if n >= 51 else None,
        "prev_sma200": float(closes.iloc[:-1].tail(200).mean()) if n >= 201 else None,
        "over5_streak": over5_streak,
        "last_date": str(closes.index[-1].date()),
        "tail": {str(d.date()): float(v) for d, v in closes.tail(45).items()} if sym in ("QQQ", "^TNX") else {},
        "fetched_kst": kst_text(ts, "%Y-%m-%d %H:%M KST"),
    }


def _yahoo_spark(symbols: list[str]) -> tuple[dict, str]:
    """야후 묶음 시세: 요청 1번에 20종목의 1년 치 종가. 로그인 열쇠가 필요 없어 잘 막히지 않는다."""
    out = {}
    try:
        http = yf.Ticker("QQQ")._data._session  # yfinance가 쓰는 접속 통로를 그대로 사용
        for i in range(0, len(symbols), 20):
            _count("yahoo")
            resp = http.get(SPARK_URL, params={"symbols": ",".join(symbols[i:i + 20]), "range": "1y", "interval": "1d"}, timeout=12)
            if resp.status_code == 429:
                return out, "blocked"
            if resp.status_code != 200:
                return out, "error"
            for item in resp.json()["spark"]["result"] or []:
                body = (item.get("response") or [{}])[0]
                stamps = body.get("timestamp") or []
                closes = ((body.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
                if not stamps or len(stamps) != len(closes):
                    continue
                meta = body.get("meta") or {}
                try:
                    tz = ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
                except Exception:  # 서버에 시간대 자료가 없을 때
                    tz = timezone(timedelta(seconds=int(meta.get("gmtoffset") or -18000)))
                days = pd.to_datetime(stamps, unit="s", utc=True).tz_convert(tz).tz_localize(None).normalize()
                ser = pd.to_numeric(pd.Series(closes, index=days), errors="coerce").dropna()
                ser = ser[~ser.index.duplicated(keep="last")]
                if ser.empty:
                    continue
                high, mkt = meta.get("regularMarketDayHigh"), meta.get("regularMarketTime")
                same_day = bool(mkt) and pd.Timestamp(mkt, unit="s", tz="UTC").tz_convert(tz).date() == ser.index[-1].date()
                out[item["symbol"]] = (ser, float(high) if high and same_day else None)
        return out, "ok"
    except Exception as e:
        return out, "blocked" if _is_rate_limit_err(e) else "error"


def _yahoo_history(symbols: list[str]) -> tuple[dict, str]:
    """묶음 시세가 안 될 때만 쓰는 예비 방법: 한 종목씩 묻되, 막히는 순간 바로 멈춘다."""
    out, t0 = {}, time.monotonic()
    for sym in symbols:
        if time.monotonic() - t0 > 25:
            break
        _count("yahoo")
        try:
            h = yf.Ticker(sym).history(period="1y", interval="1d", auto_adjust=False)
            ser = pd.to_numeric(h["Close"], errors="coerce").dropna() if h is not None and "Close" in h else pd.Series(dtype=float)
            if len(ser):
                highs = pd.to_numeric(h["High"], errors="coerce").dropna() if "High" in h else ser
                out[sym] = (ser, float(highs.iloc[-1]) if len(highs) else None)
        except Exception as e:
            if _is_rate_limit_err(e):
                return out, "blocked"
    return out, "ok" if out else "error"


def _alpaca_prices(symbols: list[str]) -> tuple[dict, str]:
    """야후가 시세까지 막을 때만 쓰는 예비 통로. Secrets에 alpaca_key / alpaca_secret이 있을 때만 동작한다."""
    key, secret = find_secret("alpaca_key"), find_secret("alpaca_secret")
    if not key or not secret:
        return {}, "no_key"
    names = {s.replace("-", "."): s for s in symbols if re.fullmatch(r"[A-Z]{1,5}(-[A-Z])?", s)}
    if not names:
        return {}, "ok"
    now, store = datetime.now(timezone.utc), _market_store()
    for feed in ("iex",) if store.get("alpaca_iex") else ("sip", "iex"):  # 전 거래소(15분 전까지) → 권한이 없으면 IEX
        bars, token = {}, None
        try:
            for _ in range(5):
                query = {
                    "symbols": ",".join(names), "timeframe": "1Day", "adjustment": "split", "feed": feed, "limit": 10000,
                    "start": (now - timedelta(days=370)).strftime("%Y-%m-%d"),
                    "end": (now - timedelta(minutes=16)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                if token:
                    query["page_token"] = token
                req = urllib.request.Request(
                    f"https://data.alpaca.markets/v2/stocks/bars?{urllib.parse.urlencode(query)}",
                    headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                for name, rows in (body.get("bars") or {}).items():
                    bars.setdefault(name, []).extend(rows)
                token = body.get("next_page_token")
                if not token:
                    break
        except urllib.error.HTTPError as e:
            if e.code == 403 and feed == "sip":
                store["alpaca_iex"] = True
                continue
            return {}, "bad_key" if e.code in (401, 403) else "blocked"
        except Exception:
            return {}, "error"
        out = {}
        for name, rows in bars.items():
            if name in names and rows:
                days = [pd.Timestamp(r["t"]).tz_convert("America/New_York").tz_localize(None).normalize() for r in rows]
                out[names[name]] = (pd.Series([float(r["c"]) for r in rows], index=days), float(rows[-1]["h"]))
        return out, "ok"
    return {}, "error"


def load_prices(symbols: list[str], force: bool = False) -> str:
    """필요한 시세만 공용 저장소에 채운다. 반환: ok | blocked | error"""
    store = _market_store()
    with store["px_lock"]:
        now = time.time()
        max_age = PRICE_RETRY_SEC if force else PRICE_TTL_SEC
        if store.get("px_slow"):  # 묶음 시세가 안 되는 동안은 한 종목씩 물어야 하므로 간격을 늘린다
            max_age = PRICE_TTL_SEC if force else PRICE_KEEP_SEC
        need = [s for s in dict.fromkeys(symbols) if now - store["px"].get(s, {}).get("tried", 0.0) >= max_age]
        if not need:
            return "blocked" if _resting("yahoo_px") else "ok"
        got, status = ({}, "blocked") if _resting("yahoo_px") else _yahoo_spark(need)
        if not _resting("yahoo_px"):
            store["px_slow"] = status == "error"
        if status == "error":
            more, status = _yahoo_history([s for s in need if s not in got])
            got.update(more)
            if status == "error" and not got and "QQQ" not in need:  # 야후 문제인지 없는 종목인지: 늘 있는 QQQ를 물어 가린다
                probe, probe_status = _yahoo_spark(["QQQ"])
                status = "ok" if "QQQ" in probe else probe_status if probe_status != "ok" else "error"
                store["px_slow"] = status == "error"
        if status != "ok" and not _resting("yahoo_px"):
            store["px_why"] = status
            _rest("yahoo_px", 300 if status == "blocked" else 60)
        spare = {}
        if status != "ok" and not _resting("alpaca"):
            spare, spare_status = _alpaca_prices([s for s in need if s not in got])
            store["alpaca_bad"] = spare_status == "bad_key"
            if spare_status != "ok":
                _rest("alpaca", 300)
        for s in need:
            entry = store["px"].setdefault(s, {"ts": 0.0, "row": None})
            hit = got.get(s) or spare.get(s)
            if hit:
                entry.update(ts=now, row={**_price_row(s, hit[0], hit[1], now), "src": "yahoo" if s in got else "alpaca"})
            if hit or status == "ok":
                entry["tried"] = now
        return status


def _price_usable(ts: float) -> bool:
    """이전에 받은 시세를 아직 보여 줘도 되는지. 장이 닫혀 있으면 마감 뒤에 받은 값은 계속 맞다."""
    if time.time() - ts < PRICE_KEEP_SEC:
        return True
    return not us_market_open() and ts >= last_data_change(close_only=True)


def price_row(symbol: str) -> dict | None:
    e = _market_store()["px"].get(symbol)
    return e["row"] if e and e["row"] and _price_usable(e["ts"]) else None


def fetch_all_market_prices(watch_tuple: tuple[str, ...], force: bool = False) -> dict:
    symbols = list(dict.fromkeys(
        ["QQQ"]
        + list(watch_tuple)
        + [t for s in MACRO_SPECS for t in s["tickers"]]
        + [t for s in INDEX_SPECS for t in s["tickers"]]
        + [t for s in KR_MARKET_SPECS for t in s["tickers"]]
        + list(SECTOR_ETFS.keys())
    ))
    status = load_prices(symbols, force)
    store = _market_store()
    out = {s: row for s in symbols if (row := price_row(s))}
    times = [store["px"][s]["ts"] for s in ["QQQ", *watch_tuple] if s in out]
    got_at = min(times) if times else time.time()
    out["_meta"] = {
        "fetched_kst": kst_text(got_at, "%Y-%m-%d %H:%M KST"),
        "late": bool(times) and status != "ok" and time.time() - got_at >= PRICE_TTL_SEC,
    }
    return out


def label_with_substitute(spec: dict, used_sym: str) -> str:
    return spec["label"] if used_sym == spec["tickers"][0] else f'{spec["label"]} [{used_sym} 대체]'


def parse_macro_from_batch(price_map: dict) -> list[dict]:
    res = []
    for spec in MACRO_SPECS:
        found, used_sym = None, None
        for sym in spec["tickers"]:
            if sym in price_map and isinstance(price_map[sym], dict) and "spot" in price_map[sym]:
                found, used_sym = price_map[sym], sym
                break
        if not found:
            res.append({"key": spec["key"], "label": spec["label"], "ok": False, "status": "⚪ 확인 못함", "level": 0, "rule": spec["rule"]})
            continue
        val, prev = found["spot"], found["prev"]
        if spec["scale_10y"] and val > 20.0:
            val /= 10.0
            prev /= 10.0
        chg_pct = ((val - prev) / prev * 100.0) if prev else 0.0
        if val >= spec["danger"]:
            status, level = "🔴 위험", 2
        elif val >= spec["warn"]:
            status, level = "🟠 경계", 1
        else:
            status, level = "🟢 안정", 0
        res.append({
            "key": spec["key"], "label": label_with_substitute(spec, used_sym), "ok": True,
            "val": val, "val_str": spec["fmt"].format(val),
            "chg_str": f"{chg_pct:+.1f}%",
            "chg_pct": chg_pct, "status": status, "level": level,
            "rule": spec["rule"], "over5_streak": found.get("over5_streak", 0),
        })
    return res


def parse_specs_from_batch(price_map: dict, specs: list[dict]) -> list[dict]:
    res = []
    for spec in specs:
        found, used_sym = None, None
        for sym in spec["tickers"]:
            if sym in price_map and isinstance(price_map[sym], dict) and "spot" in price_map[sym]:
                found, used_sym = price_map[sym], sym
                break
        if not found:
            res.append({"key": spec["key"], "label": spec["label"], "ok": False})
            continue
        res.append({
            "key": spec["key"], "label": label_with_substitute(spec, used_sym), "symbol": used_sym, "ok": True,
            "val": found["spot"], "val_str": spec["fmt"].format(found["spot"]),
            "chg_pct": found["chg_pct"], "last_date": found["last_date"],
            "sma50": found["sma50"], "sma200": found["sma200"],
            "prev": found["prev"], "prev_sma50": found["prev_sma50"], "prev_sma200": found["prev_sma200"],
        })
    return res


def parse_sectors_from_batch(price_map: dict) -> list[dict]:
    rows = []
    for etf, name in SECTOR_ETFS.items():
        if etf in price_map and isinstance(price_map[etf], dict) and "chg_pct" in price_map[etf]:
            rows.append({"etf": etf, "name": name, "chg_pct": price_map[etf]["chg_pct"]})
    rows.sort(key=lambda x: x["chg_pct"], reverse=True)
    return rows


def trend_position(p: dict | None) -> tuple[str, str]:
    if not p or "spot" not in p:
        return "⚪ 확인 못함", "unknown"
    sp, s50, s200, s20 = p["spot"], p.get("sma50"), p.get("sma200"), p.get("sma20")
    bars = p.get("bars", 0)
    if s50 is not None and s200 is not None:
        if sp >= s50 and sp >= s200:
            return "🟢 50·200일선 위 (강세)", "above_all"
        if sp < s50 and sp < s200:
            return "🔴 50·200일선 아래 (약세)", "below_all"
        return "🟡 50·200일선 사이 (혼조)", "between"
    if s20 is not None:
        if sp >= s20:
            return f"🆕 단기 강세 (20일선↑ · 상장 {bars}일)", "short_only_up"
        return f"🆕 단기 약세 (20일선↓ · 상장 {bars}일)", "short_only_dn"
    return f"🆕 상장 초기 (이평 미형성 · {bars}일)", "short_only"


# 매수 주의는 200일선 하나로만 정한다. 2010~2026년 개별주 5종목 시험에서 200일선 아래일 때 3개월 안에 15% 이상
# 빠진 경우가 35%(위일 때 21%)였고, 역배열이나 이평 간격(확산·수렴)을 더해도 34~37%로 거의 같았다.
def ma200_gap(p: dict | None) -> float | None:
    """주가가 200일선보다 몇 % 위(+)·아래(−)인지. 상장한 지 얼마 안 돼 200일선이 없으면 None."""
    s200 = (p or {}).get("sma200")
    return (p["spot"] / s200 - 1.0) * 100.0 if s200 else None


def gap_words(gap: float) -> str:
    size = f"{abs(gap):.1f}" if abs(gap) < 9.95 else f"{abs(gap):.0f}"
    return f"{size}% {'아래' if gap < 0 else '위'}"


def ma200_text(p: dict | None) -> str:
    gap = ma200_gap(p)
    if gap is None:
        return f"200일선 없음 (상장 {p['bars']}일)" if p and p.get("bars", 0) < 200 else "확인 못함"
    return gap_words(gap)


def caution_line_html(p: dict | None) -> str:
    """카드 머리 아래 한 줄: 판정의 근거인 200일선·50일선 거리. 200일선 아래면 매수 주의를 붙인다."""
    gap = ma200_gap(p)
    if gap is None:
        if not p or p.get("bars", 0) >= 200:
            return ""
        return f'<div style="font-size:12px; color:#94a3b8; margin:-2px 0 7px 0;">🆕 상장 {p["bars"]}일이라 200일선이 아직 없어 추세 판단 보류</div>'
    where = f"200일선보다 {gap_words(gap)}" + (f" · 50일선보다 {gap_words((p['spot'] / p['sma50'] - 1) * 100)}" if p.get("sma50") else "")
    if gap >= 0:
        return f'<div style="font-size:12px; color:#94a3b8; margin:-2px 0 7px 0;">{where}</div>'
    return f'<div style="font-size:12.5px; color:#fbbf24; font-weight:700; margin:-2px 0 7px 0;">⚠️ 매수 주의 · {where}</div>'


# ==================== 판정: 큰 흐름은 200일선, 위험은 옵션 변동성으로 본다 ====================
# v8.1까지는 '바닥과 천장 사이면 안정'이라고 했다. SpyForecast 옵션 기록(2010년–2026-11, 개별주 20종목과 SPY·QQQ)으로 직접 세어 보니
#   바닥이 7거래일 안에 종가로 깨진 비율 26.9% (같은 거리의 아무 가격 27.3%) → 버텨 주는 힘이 없었다
#   '안정 구간'이던 날 뒤 한 달 안에 10% 넘게 빠진 비율 17.8% (평소 18.8%) → 안전하다는 뜻이 아니었다
#   천장을 넘은 날 뒤 한 달 수익 +2.4% (평소 +2.3%) → 돌파도 신호가 아니었다
# 그래서 바닥·천장은 위치만 알려 주고, 판정은 과거에 차이가 났던 두 가지(200일선, 옵션 변동성)로만 한다.
TREND_BAND = 2.0  # 200일선 위아래 이 %까지는 갈림길 (브리핑 종합 분석과 같은 기준)
TREND_NAME = {"up": "📈 오르는 흐름", "mid": "↔️ 200일선 갈림길", "down": "📉 내리는 흐름", "": "🆕 추세 판단 보류"}
# 한 달(21거래일) 안에 10% 넘게 빠진 과거 비율. 개별주는 30일 옵션 변동성으로 찾는다 (65,224일, 종목 하나를 빼고 만든 표로 그 종목을 맞혀 봐도 비슷했다).
RISK_IV = (13.8, 16.7, 19.1, 21.1, 23.0, 25.0, 27.0, 29.0, 31.4, 34.4, 37.9, 42.4, 47.4, 52.4, 57.3, 64.3, 74.2, 86.8, 111.5)
RISK_STOCK = (0.4, 2.5, 6.5, 6.8, 9.2, 11.8, 12.4, 14.7, 17.9, 18.6, 19.1, 24.3, 30.7, 34.0, 40.0, 41.8, 46.9, 51.1, 58.4)
RISK_INDEX = {"up": 3, "mid": 8, "down": 14}  # 지수는 200일선 위치가 더 잘 갈랐다 (SPY·QQQ 7,689일)
RISK_USUAL = {True: 5, False: 19}  # 평소 (지수인지)


def trend_side(gap: float | None) -> str:
    """200일선과의 거리(%) → up / mid / down. 200일선이 없으면 빈 값."""
    return "" if gap is None else "up" if gap >= TREND_BAND else "down" if gap <= -TREND_BAND else "mid"


def status_of(spot: float, short_r: dict, alert_line: float | None) -> str:
    """카드 오른쪽 위 한마디. 주가가 200일선의 어느 쪽인지만 말한다."""
    return TREND_NAME[trend_side(short_r.get("gap200"))] if short_r.get("price_live", True) else "⚪ 시세 확인 못함"


def month_iv(short_r: dict, long_r: dict) -> float:
    """30일짜리 옵션 변동성(%): 단기와 중장기 만기 사이를 이어 어림한다."""
    t1, t2, v1, v2 = short_r["dte"], long_r["dte"], short_r["atm_iv"], long_r["atm_iv"]
    if t2 <= t1:
        return v2
    w = min(max((30 - t1) / (t2 - t1), 0.0), 1.0)
    return math.sqrt((v1 * v1 * t1 * (1 - w) + v2 * v2 * t2 * w) / (t1 + w * (t2 - t1)))


def day_move(short_r: dict, long_r: dict) -> float:
    """옵션이 보는 하루 움직임(%)"""
    return month_iv(short_r, long_r) / math.sqrt(252.0)


def month_risk(symbol: str, short_r: dict, long_r: dict) -> int | None:
    """한 달 안에 10% 넘게 빠진 과거 비율(100번 중 몇 번). 개별주는 5번 단위로 어림한다. 알 수 없으면 None."""
    if not short_r.get("price_live", True):
        return None
    if symbol in INDEX_ETFS:
        return RISK_INDEX.get(trend_side(short_r.get("gap200")))
    if short_r.get("opt_state") == "hv_fallback":
        return None
    return max(int(round(float(np.interp(month_iv(short_r, long_r), RISK_IV, RISK_STOCK)) / 5.0)) * 5, 5)


def risk_text(symbol: str, risk: int | None) -> str:
    return "옵션 값이 없어 계산 못함" if risk is None else f"100번 중 약 {risk}번 (평소 {RISK_USUAL[symbol in INDEX_ETFS]}번)"


def risk_label(symbol: str, risk: int | None, r: dict) -> str:
    """변동성을 어림했으면 그렇다고 붙인다"""
    return risk_text(symbol, risk) + (" · 변동성 어림" if risk is not None and r.get("iv_est") and symbol not in INDEX_ETFS else "")


def until_text(r: dict) -> str:
    """만기를 '1/15까지'처럼. 저장값·어림값은 이름 그대로."""
    e = r["expiry"]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e):
        return f"{int(e[5:7])}/{int(e[8:10])}까지"
    m = re.search(r"\(([^)]*)\)", e) or re.search(r"\d+일", e)  # 저장값 '단기(1–2주)' → 1–2주, 어림값 '단기 7일 추정' → 7일
    return (m.group(1) if m.groups() else m.group(0)) if m else e


def range_text(r: dict) -> str:
    return f"${r['em_low']:,.1f}–${r['em_high']:,.1f} (±{r['em_pct']:.1f}%)"


def next_earn_day(symbol: str) -> tuple[str, bool]:
    """다음 실적 발표일(YYYY-MM-DD)과 확정 여부. 이미 받아 둔 값(야후 예상치·저장값·일정표)만 쓰고 새로 묻지 않는다."""
    if symbol in INDEX_ETFS or symbol in EARN_ETFS or symbol in LEVERAGED:
        return "", False
    today = datetime.now(US_TZ).date().isoformat()
    got = []
    live = (((_market_store().get("est") or {}).get(symbol) or {}).get("data") or {})
    if live.get("date") and live["date"] >= today:
        got.append((live["date"], bool(live.get("sure"))))
    base = EARN_NEXT.get(symbol) or {}
    if base.get("day") and base["day"] >= today:
        got.append((base["day"], False))
    for e in globals().get("cal_dated") or EVENT_CALENDAR:
        tick = [t.strip().upper() for t in str(e.get("tickers", "")).replace("·", ",").split(",")]
        title = e.get("title", "")  # 분류가 '락업·실적'이어도 락업 해제 일정은 실적이 아니다
        if symbol in tick and "실적" in title and not any(w in title for w in ("해제", "락업", "보호예수")) and e.get("date", "") >= today:
            got.append((e["date"], "예상" not in title and "미확정" not in title))
    if not got:
        return "", False
    day = min([d for d, s in got if s] or [d for d, _ in got])  # 확정된 날짜가 있으면 예상일보다 먼저 쓴다
    return day, any(s for d, s in got if d == day)


# 장 마감 뒤에 실적을 내는 회사: 한국에서는 다음 날 새벽이다
AFTER_CLOSE = {"GOOGL", "GOOG", "AMZN", "META", "MSFT", "NVDA", "PLTR", "ANET", "SPCX", "MU"}


def earn_kr(symbol: str, day: str) -> tuple[str, bool]:
    """미국 발표일을 한국 날짜 '2/4'로. 발표가 장 마감 뒤인지 개장 전인지 모르는 종목은 '미국 2/3'과 False."""
    d, slot = date.fromisoformat(day), "after" if symbol in AFTER_CLOSE else ""
    live = ((_market_store()["est"].get(symbol) or {}).get("data") or {})
    if not slot and live.get("date") == day:
        slot = live.get("slot", "")
    if slot == "after":
        d += timedelta(days=1)
    return ("" if slot else "미국 ") + f"{d.month}/{d.day}", bool(slot)


def earn_in_range(symbol: str, r: dict) -> str:
    """실적 발표일이 이 범위의 만기 전이면 '📢 실적 2/24 예상 포함'. 만기 당일 발표는 장 마감 뒤가 많아 넣지 않는다."""
    day, sure = next_earn_day(symbol)
    end = range_end(r)
    if not day or not end or day >= end:
        return ""
    est = (r.get("iv_est") and not r.get("iv_how")) or r.get("opt_state") == "hv_fallback"
    return f"📢 실적 {earn_kr(symbol, day)[0]}{'' if sure else ' 예상'} 포함" + (" · 어림값이라 실적 반응은 빠짐" if est else "")


def earn_tag_html(text: str) -> str:
    return f'<br><span class="earn-tag">{html.escape(text)}</span>' if text else ""


def range_end(r: dict) -> str:
    """범위의 만기일(YYYY-MM-DD). 저장값·어림값은 남은 날로 계산한다."""
    e = str(r.get("expiry", ""))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e):
        return e
    if r.get("dte"):
        return (datetime.now(US_TZ).date() + timedelta(days=int(r["dte"]))).isoformat()
    return ""


LOCKUP_WORDS = ("해제", "보호예수", "락업")


def lockup_days(symbol: str) -> list[str]:
    """일정표에 있는 이 종목의 락업(보호예수) 해제일. '해제 직전 마지막 거래일' 같은 안내 일정은 뺀다."""
    today = datetime.now(US_TZ).date().isoformat()
    days = set()
    for e in globals().get("cal_dated") or EVENT_CALENDAR:
        tick = [t.strip().upper() for t in str(e.get("tickers", "")).replace("·", ",").split(",")]
        title = e.get("title", "")
        if symbol in tick and any(w in title for w in LOCKUP_WORDS) and "직전" not in title and e.get("date", "") >= today:
            days.add(e["date"])
    return sorted(days)


def lockup_in_range(symbol: str, r: dict) -> str:
    """해제일이 만기 당일까지 들어 있으면 '🔓 락업 해제 1/5 외 2번 포함'. 해제는 그날 장중부터 매물이 나올 수 있어 만기 당일도 넣는다."""
    end = range_end(r)
    inside = [d for d in lockup_days(symbol) if end and d <= end]
    if not inside:
        return ""
    first = inside[0]
    return f"🔓 락업 해제 {int(first[5:7])}/{int(first[8:10])}" + (f" 외 {len(inside) - 1}번" if len(inside) > 1 else "") + " 포함"


def event_tags_html(symbol: str, r: dict) -> str:
    """범위 칸 아래 표시: 실적 · 락업 해제."""
    out = earn_tag_html(earn_in_range(symbol, r))
    lock = lockup_in_range(symbol, r)
    return out + (f'<br><span class="lock-tag">{html.escape(lock)}</span>' if lock else "")


def vol_line(short_r: dict, long_r: dict, hv20: float | None) -> str:
    """옵션이 보는 하루 움직임과 최근 실제를 나란히. 해석은 붙이지 않는다."""
    real = f"최근 20일 실제 ±{hv20 / math.sqrt(252.0):.1f}%" if hv20 else ""
    if short_r.get("opt_state") == "hv_fallback":
        return f"🌊 하루 움직임 {real}" if real else "🌊 하루 움직임 확인 못함"
    return f"🌊 옵션이 보는 하루 움직임 ±{day_move(short_r, long_r):.1f}%{'(추정)' if short_r.get('iv_est') else ''}" + (f" ({real})" if real else "")


def fmt_chg(chg_pct: float | None, digits: int = 2) -> str:
    return f"{chg_pct:+.{digits}f}%" if chg_pct is not None else "등락 확인 못함"


def option_source_text(r: dict) -> str:
    state = r.get("opt_state", "live")
    if state == "live":
        how = " · 변동성은 추정" if r.get("iv_est") else " · 변동성 직접 계산" if r.get("iv_how") else ""
        return (f"야후 옵션 ({r['scan_time']} 업데이트)" if r.get("scan_time") else "야후 옵션") + how
    if state == "occ":
        return f"OCC 공식 미결제약정 ({r.get('scan_time', '')} 업데이트) · 변동성은 추정"
    if state == "prev":
        return f"이전 스캔값 ({r.get('scan_time', '')})"
    if state == "hv_fallback":
        return "HV20 변동성 기반 임시 추정 (옵션 미수신)"
    return f"{BASELINE_DATE} 저장값"


def format_alert_cushion(spot: float, alert_line: float | None, move: float | None = None) -> tuple[str, float | None]:
    """주의선까지의 거리. move(하루 움직임 %)를 주면 며칠 치인지도 적는다. 같은 9%라도 종목마다 뜻이 다르기 때문이다."""
    if alert_line is None or spot <= 0:
        return "주의선 미산출", None
    pct = (spot - alert_line) / spot * 100.0
    if pct < 0:
        return f"주의선보다 {abs(pct):.1f}% 아래", pct
    return f"주의선까지 {pct:.1f}%" + (f" (하루 움직임의 {pct / move:.1f}배)" if move else ""), pct


def check_target_hit(plan: dict | None, spot: float, day_high: float | None) -> str:
    if not isinstance(plan, dict):
        return ""
    ref_hi = max(spot, day_high) if (day_high is not None and math.isfinite(day_high)) else spot
    t2, t1 = plan.get("t2"), plan.get("t1")
    if t2 and ref_hi >= float(t2):
        return f"🎯 2차 목표(${float(t2):,.1f}) 도달"
    if t1 and ref_hi >= float(t1):
        via = "장중 터치" if spot < float(t1) else "도달"
        return f"🎯 1차 목표(${float(t1):,.1f}) {via}"
    return ""


# ==================== 옵션 계산 엔진 (실패는 캐시하지 않음) ====================
def bs_gamma(S, K, T, r, sigma):
    sigma = np.maximum(sigma, 1e-4)
    T = max(float(T), 1.0 / 365.0)
    sqrt_t = math.sqrt(T)
    d1 = (np.log(S / K) + (r + 0.5 * sigma**2) * T) / (sigma * sqrt_t)
    pdf = np.exp(-0.5 * d1**2) / math.sqrt(2.0 * math.pi)
    return pdf / (S * sigma * sqrt_t)


def get_dte(expiry_str: str) -> int:
    now = datetime.now(timezone.utc).date()
    return max((datetime.strptime(expiry_str, "%Y-%m-%d").date() - now).days, 1)


def pick_short_and_long_expiries(expirations: list[str]):
    """옵션이 몰리는 만기만 고른다. 단기는 그 주의 마지막 만기(보통 금요일) 중 8일, 중장기는 월간 만기(셋째 금요일) 중 50일에 가장 가까운 것.
    날짜만 보고 고르면 거의 빈 만기가 걸려 바닥·천장이 날마다 튄다 (2026년 10–12월 NVDA는 59일 중 26일이 그랬다)."""
    if not expirations:
        return None, None
    now = datetime.now(timezone.utc).date()
    every = [(e, max((date.fromisoformat(e) - now).days, 1), date.fromisoformat(e)) for e in sorted(expirations)]
    week = list({p[2].isocalendar()[:2]: p for p in every}.values())  # 같은 주에서는 뒤의 만기가 남는다
    month = [p for p in week if 15 <= (p[2] + timedelta(days=4 - p[2].weekday())).day <= 21]

    def pick(pools: list, target: int) -> str:
        return min(next(pool for pool in pools if pool), key=lambda p: abs(p[1] - target))[0]

    short_exp = pick([[p for p in pool if 3 <= p[1] <= 16] for pool in (week, every)] + [every], 8)
    rest = [p for p in every if p[0] != short_exp]
    if not rest:
        return short_exp, short_exp
    return short_exp, pick([[p for p in pool if 25 <= p[1] <= 105 and p[0] != short_exp] for pool in (month, every)] + [rest], 50)


def select_expirations_by_targets(expirations: list, targets: list, max_dte: int = 120) -> list:
    if not expirations:
        return []
    now = datetime.now(timezone.utc).date()
    parsed = [(e, max((datetime.strptime(e, "%Y-%m-%d").date() - now).days, 1)) for e in expirations]
    pool = [p for p in parsed if p[1] <= max_dte] or parsed[:2]
    chosen, seen = [], set()
    for tgt in targets:
        cand = [p for p in pool if p[0] not in seen]
        if not cand:
            break
        best = min(cand, key=lambda x: abs(x[1] - tgt))[0]
        chosen.append(best)
        seen.add(best)
    return sorted(chosen) if chosen else [pool[0][0]]


def _is_rate_limit_err(exc: Exception) -> bool:
    s = str(exc).lower()
    return any(k in s for k in ("429", "too many requests", "rate limit", "ratelimit"))


def _chain_table(calls: pd.DataFrame, puts: pd.DataFrame) -> tuple[pd.DataFrame, float] | None:
    """야후 만기표를 행사가별 콜·풋 표로 정리한다. 반환: (표, 대표 변동성)"""
    if calls is None or puts is None or (calls.empty and puts.empty):
        return None
    calls, puts = calls.copy(), puts.copy()
    for df in (calls, puts):
        for col in ("openInterest", "volume", "impliedVolatility", "strike", "bid", "ask", "lastPrice"):
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0) if col in df.columns else 0.0
        df["strike"] = df["strike"].round(2)
        df["quote"] = np.where((df["bid"] > 0) & (df["ask"] >= df["bid"]), (df["bid"] + df["ask"]) / 2.0, 0.0)  # 사자·팔자의 가운데. 장이 닫히면 0
        df["traded"] = 0.0  # 마지막으로 거래된 시각(초). 모르면 0
        if "lastTradeDate" in df.columns:
            when = pd.to_datetime(df["lastTradeDate"], utc=True, errors="coerce")
            df["traded"] = (when - pd.Timestamp(0, tz="UTC")).dt.total_seconds().fillna(0.0)

    valid_ivs = pd.concat([
        calls.loc[calls["impliedVolatility"] > 0.05, "impliedVolatility"],
        puts.loc[puts["impliedVolatility"] > 0.05, "impliedVolatility"],
    ])
    fallback_iv = float(valid_ivs.median()) if len(valid_ivs) > 0 else 0.35

    sides = []
    for df, p in ((calls, "c"), (puts, "p")):
        if df.empty:
            sides.append(pd.DataFrame(columns=["strike", f"{p}_oi", f"{p}_vol", f"{p}_iv", f"{p}_quote", f"{p}_last", f"{p}_traded"], dtype=float))
            continue
        sub = df[["strike", "openInterest", "volume", "impliedVolatility", "quote", "lastPrice", "traded"]].copy()
        sub["iv"] = np.where(sub["impliedVolatility"] > 0.05, sub["impliedVolatility"], fallback_iv)
        sides.append(sub.groupby("strike", as_index=False).agg(
            **{f"{p}_oi": ("openInterest", "sum"), f"{p}_vol": ("volume", "sum"), f"{p}_iv": ("iv", "mean"),
               f"{p}_quote": ("quote", "first"), f"{p}_last": ("lastPrice", "first"), f"{p}_traded": ("traded", "first")}
        ))
    table = pd.merge(sides[0], sides[1], on="strike", how="outer").fillna(0.0).sort_values("strike")
    if table.empty:
        return None
    table["c_iv"] = np.where(table["c_iv"] > 0.05, table["c_iv"], fallback_iv)
    table["p_iv"] = np.where(table["p_iv"] > 0.05, table["p_iv"], fallback_iv)
    return table, fallback_iv


# ---------- 변동성이 진짜인지 확인 (v10.8) ----------
# 미국 장이 닫히고 몇 시간이 지나면 야후는 변동성 칸에 12.5%·6.25% 같은 임시값을 넣는다. 이 앱은 업데이트 시각이 지난 뒤 누가 처음 열 때 옵션을 받으므로,
# 그때가 한국 낮이면(재시작 포함) 임시값을 진짜로 읽었다 (2026-12-29 15:21 QQQ: 두 만기 모두 12.5%, 옵션 가격으로는 약 17%와 20%).
# 그래서 호가가 살아 있고 가격과 맞을 때만 야후 값을 쓰고, 아니면 마지막으로 거래된 옵션 가격에서 변동성을 거꾸로 계산한다.
IV_RATE = 0.0425
_erf = np.vectorize(math.erf, otypes=[float])


def iv_from_price(price, spot: float, strike, years, call: bool) -> np.ndarray:
    """옵션 가격에 맞는 변동성을 반씩 좁혀 가며 찾는다 (블랙숄즈). 맞는 값이 없는 가격이면 NaN."""
    price, strike, years = (np.asarray(x, dtype=float) for x in (price, strike, years))
    paid = strike * np.exp(-IV_RATE * years)
    lo, hi = np.full(strike.shape, 0.01), np.full(strike.shape, 5.0)
    for _ in range(20):
        mid = (lo + hi) / 2.0
        width = mid * np.sqrt(years)
        d1 = (np.log(spot / strike) + IV_RATE * years) / width + width / 2.0
        value = spot * (1.0 + _erf(d1 / math.sqrt(2.0))) / 2.0 - paid * (1.0 + _erf((d1 - width) / math.sqrt(2.0))) / 2.0
        if not call:
            value = value + paid - spot
        low = value < price
        lo, hi = np.where(low, mid, lo), np.where(low, hi, mid)
    return np.where((price > 0) & (lo > 0.01) & (hi < 5.0), (lo + hi) / 2.0, np.nan)


def _read_iv(table: pd.DataFrame, fallback_iv: float, spot: float, expiry: str) -> tuple[pd.DataFrame, float, str]:
    """야후가 적어 준 변동성을 믿어도 되는지 보고, 아니면 옵션 가격으로 계산한다. 반환: (표, 대표 변동성, 구한 방법)
    구한 방법: yahoo = 야후 값 그대로 / price = 옵션 가격으로 계산 / rough = 계산했지만 거래가 드물어 부정확 / 빈 값 = 못 구함"""
    t = table.reset_index(drop=True)
    strike = t["strike"].to_numpy(dtype=float)
    away = np.abs(strike / spot - 1.0)
    order = np.argsort(away, kind="stable")
    two = order[:2]  # 대표 변동성은 주가에 가장 가까운 두 행사가에서 나온다
    near = order[:8][away[order[:8]] <= max(0.05, float(away[two].max()))]
    shut = datetime.strptime(expiry, "%Y-%m-%d").replace(hour=16, tzinfo=US_TZ).timestamp()
    closed = last_data_change(close_only=True) - 1200  # 직전 거래일 16:00 (단축 거래일은 13:00)
    if datetime.fromtimestamp(closed, US_TZ).date().isoformat() in US_HALF_DAYS:
        closed -= 10800
    quoted = time.time() if us_market_open() else closed

    own = {}
    for p in ("c", "p"):
        quote, traded = t[f"{p}_quote"].to_numpy(dtype=float), t[f"{p}_traded"].to_numpy(dtype=float)
        last = np.where(traded >= closed - 23400, t[f"{p}_last"].to_numpy(dtype=float), np.nan)  # 직전 거래일 9:30보다 오래된 거래는 버린다
        years = np.maximum(shut - np.where(quote > 0, quoted, traded), 21600.0) / 31536000.0
        own[p], use = np.full(len(strike), np.nan), away <= 0.4
        own[p][use] = iv_from_price(np.where(quote > 0, quote, last)[use], spot, strike[use], years[use], p == "c")

    # 주가에 가까운 행사가에서 콜끼리, 풋끼리 평균(최근에 거래된 것일수록 크게)을 낸 뒤 둘을 다시 평균한다.
    # 거래 시각의 주가 차이·배당·금리 때문에 생기는 오차는 콜과 풋에서 반대로 나타나 서로 지워진다.
    got, atm, how = [], 0.0, ""
    for p in ("c", "p"):
        ok = near[np.isfinite(own[p][near])]
        if len(ok):
            late = np.where(t[f"{p}_quote"].to_numpy(dtype=float)[ok] > 0, 0.0, np.maximum(quoted - t[f"{p}_traded"].to_numpy(dtype=float)[ok], 0.0) / 60.0)
            w = 1.0 / (late + 15.0)
            mean = float(np.average(own[p][ok], weights=w))
            got.append((mean, float(np.average(late, weights=w)), np.abs(own[p][ok] - mean)))
    if len(got) == 2 and got[0][0] + got[1][0] > 0.10:  # 평균 5% 이하는 가격이 잘못 온 것으로 본다
        atm = (got[0][0] + got[1][0]) / 2.0
        off = np.concatenate([got[0][2], got[1][2]])
        # 거래가 4건은 되고, 마감 1시간 안에 몰려 있고, 서로 비슷할 때만 믿는다
        how = "price" if len(off) >= 4 and max(got[0][1], got[1][1]) <= 60.0 and float(np.median(off)) <= atm * 0.15 else "rough"

    yahoo = t.loc[two, ["c_iv", "p_iv"]].to_numpy(dtype=float)
    alive = bool((t.loc[two, ["c_quote", "p_quote"]].to_numpy(dtype=float) > 0).all())
    if alive and np.ptp(yahoo) > 1e-4 and (not how or 0.8 <= yahoo.mean() / atm <= 1.25):
        return table, fallback_iv, "yahoo"
    if not how:
        return table, 0.0, ""
    side = np.where(strike < spot, own["p"], own["c"])  # 주가에서 먼 행사가는 외가격 쪽 가격이 더 정확하다
    good = np.isfinite(side) & (side > atm * 0.5) & (side < atm * 3.0)
    iv = np.interp(strike, strike[good], side[good]) if good.any() else np.full(len(strike), atm)
    iv[near] = atm
    return t.assign(c_iv=iv, p_iv=iv), atm, how


def _analyze_chain(table: pd.DataFrame, fallback_iv: float, spot: float, expiry: str, wide: bool, extra: dict) -> dict | None:
    """행사가별 표에서 바닥·천장·주의선·예상 변동폭을 계산한다 (데이터 출처와 무관하게 같은 계산)."""
    try:
        df = table.copy()
        dte = get_dte(expiry)
        T = dte / 365.0
        r = 0.0425

        c_gam = bs_gamma(spot, df["strike"].values, T, r, df["c_iv"].values)
        p_gam = bs_gamma(spot, df["strike"].values, T, r, df["p_iv"].values)
        df["c_gex"] = c_gam * df["c_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
        df["p_gex"] = -p_gam * df["p_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
        df["net_gex"] = df["c_gex"] + df["p_gex"]

        lo_m, hi_m = (0.62, 1.38) if wide else (0.75, 1.25)
        near = df[(df["strike"] >= spot * lo_m) & (df["strike"] <= spot * hi_m)].copy()
        if near.empty:
            near = df.copy()

        up = near[near["strike"] > spot * 1.0005]  # 천장은 주가 위, 바닥은 주가 아래에서만 고른다
        dn = near[near["strike"] < spot * 0.9995]

        if not up.empty and up["c_oi"].max() > 0:
            ceil = float(up.loc[up["c_oi"].idxmax(), "strike"]) if wide or up["c_gex"].max() <= 0 else float(up.loc[up["c_gex"].idxmax(), "strike"])
        else:
            ceil = float(near.loc[near["c_oi"].idxmax(), "strike"]) if near["c_oi"].max() > 0 else spot

        if not dn.empty and dn["p_oi"].max() > 0:
            floor = float(dn.loc[dn["p_oi"].idxmax(), "strike"]) if wide or dn["p_gex"].min() >= 0 else float(dn.loc[dn["p_gex"].idxmin(), "strike"])
        else:
            floor = float(near.loc[near["p_oi"].idxmax(), "strike"]) if near["p_oi"].max() > 0 else spot

        if floor >= ceil:
            above = near[near["strike"] >= spot]
            if not above.empty and above["c_oi"].max() > 0:
                ceil = float(above.loc[(above["c_oi"] if wide or above["c_gex"].max() <= 0 else above["c_gex"]).idxmax(), "strike"])
            below = near[(near["strike"] <= spot) & (near["strike"] < ceil)]
            if not below.empty and below["p_oi"].max() > 0:
                floor = float(below.loc[(below["p_oi"] if wide or below["p_gex"].min() >= 0 else -below["p_gex"]).idxmax(), "strike"])
            if floor >= ceil:
                return None

        up2 = up[up["strike"] > ceil]
        ceil2 = float(up2.loc[up2["c_oi"].idxmax(), "strike"]) if not up2.empty and up2["c_oi"].max() > 0 else None
        dn2 = dn[dn["strike"] < floor]
        floor2 = float(dn2.loc[dn2["p_oi"].idxmax(), "strike"]) if not dn2.empty and dn2["p_oi"].max() > 0 else None

        grid = np.linspace(spot * 0.72, spot * 1.28, 55)
        s_col = grid[:, None]
        k_row = near["strike"].values[None, :]
        curve = np.sum(
            bs_gamma(s_col, k_row, T, r, near["c_iv"].values[None, :]) * near["c_oi"].values[None, :]
            - bs_gamma(s_col, k_row, T, r, near["p_iv"].values[None, :]) * near["p_oi"].values[None, :],
            axis=1,
        )
        al, best_d = None, 1e9
        for i in range(len(grid) - 1):
            v1, v2 = curve[i], curve[i + 1]
            if not v1 <= 0 < v2:  # 아래쪽이 거친 방향으로 바뀌는 곳만 주의선이다
                continue
            cand = float(grid[i] + abs(v1) / (abs(v1) + abs(v2)) * (grid[i + 1] - grid[i]))
            if abs(cand - spot) < best_d:
                best_d, al = abs(cand - spot), cand

        atm_rows = near.iloc[(near["strike"] - spot).abs().argsort()[:2]]
        atm_iv = float(np.mean([atm_rows["c_iv"].mean(), atm_rows["p_iv"].mean()]))
        if not math.isfinite(atm_iv) or atm_iv <= 0.05:
            atm_iv = fallback_iv
        em_dollar = spot * atm_iv * math.sqrt(T)
        em_pct = (em_dollar / spot) * 100.0

        k_arr, coi_arr, poi_arr = near["strike"].values, near["c_oi"].values, near["p_oi"].values
        payouts = [float(np.sum(np.maximum(kt - k_arr, 0.0) * coi_arr) + np.sum(np.maximum(k_arr - kt, 0.0) * poi_arr)) for kt in k_arr]
        center = float(k_arr[int(np.argmin(payouts))]) if payouts else spot

        tot_c_vol, tot_p_vol = float(df["c_vol"].sum()), float(df["p_vol"].sum())
        tot_c_oi, tot_p_oi = float(df["c_oi"].sum()), float(df["p_oi"].sum())
        tot_oi = int(tot_c_oi + tot_p_oi)

        near_oi = float(near["c_oi"].sum() + near["p_oi"].sum())
        top = float((near["c_oi"] + near["p_oi"]).max() / near_oi) if near_oi > 0 else 1.0
        thin = tot_oi < LOW_LIQ_OI_THRESHOLD or near_oi < 3000 or (near_oi < 10000 and top >= 0.6)  # 한 행사가에 60% 넘게 몰리면 그 한 곳이 바닥·천장이 된다
        return {
            "low_liquidity": thin,
            "tot_oi": tot_oi,
            "expiry": expiry, "dte": dte, "atm_iv": atm_iv * 100.0,
            "em_pct": em_pct, "em_low": spot - em_dollar, "em_high": spot + em_dollar,
            "ceil": ceil, "ceil2": ceil2, "floor": floor, "floor2": floor2,
            "alert_line": al, "center": center,
            "net_gex": float(df["net_gex"].sum()),
            "vol_pc": (tot_p_vol / tot_c_vol) if tot_c_vol > 0 else 0.0,
            "oi_pc": (tot_p_oi / tot_c_oi) if tot_c_oi > 0 else 0.0,
            "near_df": near,
            **extra,
        }
    except Exception:
        return None


# ==================== 옵션 기준 매수·매도 검토가 ====================
# 매수: 옵션이 예상하는 변동폭(1σ)의 0.5~1.5배 아래에서 풋 미결제가 가장 많은 가격. 바닥이 그 구간 안이면 바닥을 그대로 쓴다.
# 매도: 같은 거리만큼 위에서 콜 미결제가 가장 많은 가격. 천장이 그 구간 안이면 천장을 그대로 쓴다.
# 업데이트할 때 한 번 정하고 다음 업데이트까지 고정한다. 주가를 따라 같이 움직이면 영영 닿지 않기 때문이다.
BAND_NEAR, BAND_FAR = 0.5, 1.5
# 같은 거리에 지정가를 걸었을 때 만기 전에 실제로 닿은 비율(%). 거리 단위는 1σ. 지수는 SPY(실제 VIX)로, 개별주는 8종목(GOOGL·AMZN·META·NVDA·
# PLTR·INTC·DIS·BA)의 실제 옵션 변동성(SpyForecast 기록)과 일봉 고가·저가로 셌다(2010-06–2026-11, 24,832일). 200일선 위와 아래를 따로 쟀는데 거의 같다.
TOUCH_DIST = (0.0, 0.1, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0)
TOUCH_PCT = {  # (방향, 기간, 지수 / 200일선 위 / 200일선 아래)
    ("buy", "s", "지수"): (100, 81, 66, 45, 31, 20, 12, 8, 3, 1),
    ("buy", "s", "위"): (100, 84, 71, 52, 36, 25, 16, 11, 5, 1),
    ("buy", "s", "아래"): (100, 84, 73, 54, 39, 27, 19, 13, 6, 1),
    ("buy", "l", "지수"): (100, 83, 66, 42, 27, 18, 13, 9, 5, 1),
    ("buy", "l", "위"): (100, 87, 72, 51, 34, 22, 15, 9, 4, 1),
    ("buy", "l", "아래"): (100, 88, 73, 54, 38, 25, 16, 10, 4, 1),
    ("sell", "s", "지수"): (100, 89, 77, 54, 32, 16, 8, 3, 0, 0),
    ("sell", "s", "위"): (100, 89, 78, 59, 41, 28, 19, 12, 5, 1),
    ("sell", "s", "아래"): (100, 88, 78, 60, 45, 32, 22, 14, 6, 1),
    ("sell", "l", "지수"): (100, 94, 84, 63, 39, 19, 6, 2, 0, 0),
    ("sell", "l", "위"): (100, 94, 84, 68, 53, 39, 28, 20, 10, 3),
    ("sell", "l", "아래"): (100, 93, 84, 68, 53, 40, 28, 18, 7, 2),
}
INDEX_ETFS = {"QQQ", "QQQM", "SPY", "VOO", "IVV", "VTI", "DIA", "IWM", "RSP"}


def _review_price(r: dict, spot: float, side: str, limit: float | None = None) -> float:
    """만기 하나의 검토가. limit(단기 값)을 주면 그보다 현재가에서 먼 값만 고른다 (중장기가 단기보다 가까워지지 않게)."""
    unit = r["em_pct"] / 100.0
    if side == "buy":
        lo, hi = spot * max(1 - BAND_FAR * unit, 0.02), spot * max(1 - BAND_NEAR * unit, 0.05)
        mid = spot * max(1 - unit, 0.05)
        if limit is not None:
            hi, mid = min(hi, limit * 0.995), min(mid, limit * 0.995)
        wall, oi = r["floor"], "p_oi"
    else:
        lo, mid, hi = spot * (1 + BAND_NEAR * unit), spot * (1 + unit), spot * (1 + BAND_FAR * unit)
        if limit is not None:
            lo, mid = max(lo, limit * 1.005), max(mid, limit * 1.005)
        wall, oi = r["ceil"], "c_oi"
    if lo <= wall <= hi:
        return float(wall)
    near = r["near_df"]
    walls = near[(near["strike"] >= lo) & (near["strike"] <= hi) & (near[oi] > 0)]
    if r["low_liquidity"] or walls.empty:
        return round(mid, 2)
    return float(walls.loc[walls[oi].idxmax(), "strike"])


def make_price_plan(short_r: dict, long_r: dict, spot: float) -> dict:
    plan = {"spot": spot}
    for side in ("buy", "sell"):
        first = _review_price(short_r, spot, side)
        plan[side] = {"s": (first, short_r["expiry"])}
        if long_r["expiry"] != short_r["expiry"]:
            plan[side]["l"] = (_review_price(long_r, spot, side, limit=first), long_r["expiry"])
    return plan


def touch_text(symbol: str, r: dict, spot: float, price: float, expiry: str, side: str, key: str) -> str:
    """지금 거리에서 만기 전에 그 가격에 닿은 과거 비율"""
    where = "지수" if symbol in INDEX_ETFS else "아래" if (r.get("gap200") or 0.0) < 0 else "위"
    unit = r["atm_iv"] / 100.0 * math.sqrt(get_dte(expiry) / 365.0)
    pct = float(np.interp(abs(price / spot - 1) / unit, TOUCH_DIST, TOUCH_PCT[(side, key, where)])) if unit > 0 else 0.0
    return f"약 {max(int(round(pct / 5.0)) * 5, 5)}%" if pct >= 5 else "5% 미만"


def review_view(symbol: str, r: dict, spot: float, side: str, key: str) -> dict | None:
    """정해 둔 검토가를 지금 주가와 비교한다. 옵션 값이 없거나 만기가 지났으면 None."""
    price, expiry = ((r.get("plan") or {}).get(side) or {}).get(key) or (None, "")
    if not price or not r.get("price_live", True) or expiry < datetime.now(US_TZ).date().isoformat():
        return None
    out = {"price": f"${price:,.1f}" if price >= 20 else f"${price:,.2f}", "until": f"{int(expiry[5:7])}/{int(expiry[8:10])}"}
    if (spot <= price) if side == "buy" else (spot >= price):
        return {**out, "gap": "도달", "odds": "이미 닿았습니다"}
    return {**out, "gap": f"{(price - spot) / spot * 100.0:+.1f}%", "odds": f"과거 닿은 비율 {touch_text(symbol, r, spot, price, expiry, side, key)}"}


def review_cells_html(symbol: str, short_r: dict, long_r: dict, spot: float) -> str:
    """관심종목 카드: 왼쪽 매수, 오른쪽 매도."""
    cells, found = "", False
    for side, title in (("buy", "🛒 매수 검토가"), ("sell", "💰 매도 검토가")):
        lines = []
        for name, r, key in (("단기", short_r, "s"), ("중장기", long_r, "l")):
            v = review_view(symbol, r, spot, side, key)
            found = found or bool(v)
            lines.append(f'{name} {v["price"]} <span style="color:#94a3b8; font-weight:500;">({v["gap"]})</span>' if v else f"{name} -")
        dim = ' style="opacity:0.6;"' if side == "buy" and (short_r.get("gap200") or 0.0) < 0 else ""
        cells += f'<div class="stock-cell"{dim}><span class="stock-cell-label">{title}</span><span class="stock-cell-val">{"<br>".join(lines)}</span></div>'
    return cells if found else ""


def review_box_html(symbol: str, short_r: dict, long_r: dict, spot: float, sma200: float | None) -> str:
    """종목검색 화면의 매수·매도 검토가 상자."""
    cells = ""
    for name, r, key in (("단기", short_r, "s"), ("중장기", long_r, "l")):
        for side, icon, word in (("buy", "🛒", "매수"), ("sell", "💰", "매도")):
            v = review_view(symbol, r, spot, side, key)
            if v:
                dim = ' style="opacity:0.55;"' if side == "buy" and sma200 and spot < sma200 else ""
                cells += (
                    f'<div class="stock-cell"{dim}><span class="stock-cell-label">{icon} {name} {word} · {v["until"]} 만기까지</span>'
                    f'<span class="stock-cell-val" style="font-size:16px;">{v["price"]} <span style="font-size:12.5px; color:#94a3b8;">({v["gap"]})</span></span>'
                    f'<span class="stock-cell-label" style="margin:2px 0 0 0;">{v["odds"]}</span></div>'
                )
    if not cells:
        return ""
    notes = []
    if sma200 and spot < sma200:
        notes.append(
            "⚠️ 200일선 아래입니다. 과거 SPY는 이런 때 3개월 안 최대 하락이 보통 5%였습니다 (위에서는 3%)." if symbol in INDEX_ETFS
            else "⚠️ 200일선 아래입니다. 과거 개별주는 이런 때 3개월 안에 15% 이상 빠진 경우가 35%였습니다 (위에서는 21%)."
        )
        notes.append("🧭 그래서 매수 검토가는 흐리게 표시했습니다. 과거 시험에서 200일선 아래일 때 추가 매수를 쉬면, 결과가 나쁜 10%의 손실이 -25%에서 -18%로 줄었습니다.")
    if short_r.get("iv_est"):
        notes.append("🔁 변동성을 추정해 계산한 값이라 평소보다 정확도가 낮습니다.")
    if short_r.get("low_liquidity"):
        notes.append("⚠️ 옵션 거래가 얇아, 옵션이 쌓인 가격 대신 예상 범위만으로 정한 값이 섞여 있습니다.")
    note_html = "".join(f'<div style="font-size:12px; color:#fbbf24; margin-top:6px; line-height:1.5;">{html.escape(t)}</div>' for t in notes)
    return (
        f'<div class="stock-card"><div style="font-size:13.5px; font-weight:700; margin-bottom:8px;">🛒💰 {html.escape(symbol)} 매수·매도 검토가 '
        f'<span style="font-size:11.5px; color:#94a3b8; font-weight:500;">옵션 값으로 계산 · 추천 아님</span></div>'
        f'<div class="stock-grid">{cells}</div>{note_html}'
        f'<div style="font-size:11px; color:#94a3b8; margin-top:6px; line-height:1.55;">검토가는 예상 범위의 0.5–1.5배 거리에서 옵션이 가장 많이 쌓인 가격입니다. 매도 검토가는 올랐을 때 이익을 챙기는 가격이라 하락을 막아 주지 않습니다.<br>'
        f'주가 ${short_r["plan"]["spot"]:,.2f}일 때 정한 값 ({html.escape(short_r.get("scan_time", ""))}) · 다음 업데이트까지 고정</div></div>'
    )


LIVE_TAG = {"source": "최신 옵션 스캔 (Yahoo 추정 · 15분 지연)", "opt_state": "live"}


def option_fresh(ts: float) -> bool:
    """다시 받을 필요가 없는지. 장중엔 30분, 장이 닫혀 있으면 값이 바뀌는 시각까지. 업데이트 시각 전에 받은 값은 다시 받는다."""
    if ts < last_data_change():
        return False
    return not us_market_open() or time.time() - ts < OPTION_TTL_SEC


# ---------- ① 야후 ----------
def _yahoo_chain(symbol: str, expiry: str, tk=None, listed: bool = False) -> tuple[tuple | None, str]:
    """만기표 1장 = 요청 1번. (예전에는 만기 목록까지 매번 다시 받아 2번이었다)"""
    store = _market_store()
    hit = store["chain"].get((symbol, expiry))
    if hit and (option_fresh(hit["ts"]) or (listed and hit["ts"] >= last_data_change())):
        return hit["table"], "ok"
    try:
        if tk is None:
            tk = yf.Ticker(symbol)
            saved = store["exp"].get(symbol)
            if saved:
                tk._expirations = dict(saved["map"])
        _count("yahoo")
        ch = tk.option_chain(expiry)
        table = _chain_table(ch.calls, ch.puts)
        if table is None or float(table[0]["c_oi"].sum() + table[0]["p_oi"].sum()) <= 0:
            return None, "empty"
        store["chain"][(symbol, expiry)] = {"ts": time.time(), "table": table}
        return table, "ok"
    except Exception as e:
        return None, "blocked" if _is_rate_limit_err(e) else "error"


def _yahoo_chains(symbol: str) -> tuple[dict | None, str]:
    """단기·중장기 만기표 2장. 처음 보는 종목만 만기 목록을 1번 더 묻는다."""
    store = _market_store()
    status = "empty"
    for use_saved in (True, False):
        tk = yf.Ticker(symbol)
        saved = store["exp"].get(symbol)
        try:
            if use_saved:
                if not saved or time.time() - saved["ts"] > 3 * 86400:
                    continue
                tk._expirations = dict(saved["map"])
            else:
                _count("yahoo")
            today = datetime.now(US_TZ).date().isoformat()
            exps = sorted(e for e in tk.options if e >= today)
        except Exception as e:
            return None, "blocked" if _is_rate_limit_err(e) else "error"
        if not exps:
            continue
        s_exp, l_exp = pick_short_and_long_expiries(exps)
        out = {"exps": exps}
        for key, exp in (("s", s_exp), ("l", l_exp)):
            table, status = _yahoo_chain(symbol, exp, tk)
            if table is None:
                break
            out[key] = (exp, *table)
        if "l" in out:
            known = dict(getattr(tk, "_expirations", None) or {})  # 라이브러리가 바뀌어 없어지면 그냥 매번 1번 더 묻는다
            if known:
                store["exp"][symbol] = {"ts": time.time(), "map": known}
            return out, "ok"
        if status != "empty":
            return None, status
    return None, status


# ---------- ② OCC (미국 옵션 청산소) ----------
def _occ_table(symbol: str) -> tuple[pd.DataFrame | None, str]:
    """전 만기 미결제약정을 요청 1번에 받는다. 하루 한 번만 바뀌는 값이라 종목당 하루 1–2번이면 충분하다."""
    store = _market_store()
    hit = store["occ"].get(symbol)
    if hit and hit["ts"] >= last_data_change():
        return hit["df"], hit["status"]
    code = re.sub(r"[^A-Z0-9]", "", symbol)
    try:
        _count("occ")
        req = urllib.request.Request(
            f"{OCC_URL}?{urllib.parse.urlencode({'symbolType': 'U', 'symbol': code})}",
            headers={"User-Agent": f"Mozilla/5.0 (compatible; option-radar/{APP_VERSION}; personal use)"},
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            lines = resp.read(12_000_000).decode("utf-8", "replace").splitlines()
    except urllib.error.HTTPError as e:
        return None, "blocked" if e.code in (401, 403, 429) else "error"
    except Exception:
        return None, "error"

    head = next((i for i, ln in enumerate(lines) if ln.startswith("ProductSymbol")), None)
    if head is None:
        status = "none" if any("no data" in ln.lower() for ln in lines[:20]) else "error"
        if status == "none":
            store["occ"][symbol] = {"ts": time.time(), "df": None, "status": "none"}
        return None, status
    today = datetime.now(US_TZ).date()
    last_day = today + timedelta(days=400)
    rows = []
    for ln in lines[head + 1:]:
        f = [x.strip() for x in ln.split("\t") if x.strip()]
        if len(f) != 10 or f[0] != code:  # 특수계약(1NVDA, NVDA1 등) 제외
            continue
        try:
            exp = datetime(int(f[1]), int(f[2]), int(f[3])).date()
            if today <= exp <= last_day:
                rows.append((exp.isoformat(), round(float(f"{int(f[4])}.{f[5]}"), 2), float(f[7].replace(",", "")), float(f[8].replace(",", ""))))
        except ValueError:
            continue
    if not rows:
        return None, "error"
    df = pd.DataFrame(rows, columns=["expiry", "strike", "c_oi", "p_oi"]).groupby(["expiry", "strike"], as_index=False).sum()
    store["occ"][symbol] = {"ts": time.time(), "df": df, "status": "ok"}
    return df, "ok"


def _guess_iv(symbol: str, hv20: float | None) -> tuple[float, float, str]:
    """OCC에는 변동성이 없어서 대신 쓸 값: 직전 야후 스캔 → 저장값 → 최근 20일 실제 변동성."""
    seen = _market_store()["iv"].get(symbol)
    if seen and time.time() - seen["ts"] < OPTION_KEEP_DAYS * 86400:
        return seen["s"], seen["l"], f"{kst_text(seen['ts'], '%m/%d')} 야후 변동성"
    base_age = (datetime.now(KST).date() - datetime.strptime(BASELINE_DATE, "%Y-%m-%d").date()).days
    if symbol in BASELINE_CHANNELS and base_age <= BASELINE_EXPIRE_DAYS:
        iv = BASELINE_CHANNELS[symbol]["iv"] / 100.0
        return iv, iv, f"{BASELINE_DATE[5:].replace('-', '/')} 저장 변동성"
    if hv20 and hv20 > 5.0:
        return hv20 / 100.0, hv20 / 100.0, "최근 20일 실제 변동성"
    return 0.35, 0.35, "평균 변동성 35%"


def _occ_chain(df: pd.DataFrame, expiry: str, iv: float) -> tuple[pd.DataFrame, float] | None:
    sub = df[df["expiry"] == expiry]
    if sub.empty or float(sub["c_oi"].sum() + sub["p_oi"].sum()) <= 0:
        return None
    table = sub[["strike", "c_oi", "p_oi"]].sort_values("strike").reset_index(drop=True)
    return table.assign(c_vol=0.0, p_vol=0.0, c_iv=iv, p_iv=iv), iv


def _occ_chains(symbol: str, hv20: float | None) -> tuple[dict | None, str]:
    df, status = _occ_table(symbol)
    if df is None:
        return None, status
    exps = sorted(df["expiry"].unique())
    s_exp, l_exp = pick_short_and_long_expiries(exps)
    iv_s, iv_l, note = _guess_iv(symbol, hv20)
    s_t, l_t = _occ_chain(df, s_exp, iv_s), _occ_chain(df, l_exp, iv_l)
    if s_t is None or l_t is None:
        return None, "thin"
    return {"exps": exps, "s": (s_exp, *s_t), "l": (l_exp, *l_t), "iv_note": note}, "ok"


# ---------- 순서대로 묻기 ----------
def _live_chain(symbol: str, table: pd.DataFrame, fallback_iv: float, spot: float, expiry: str, hv20: float | None) -> tuple[pd.DataFrame, float, dict]:
    """야후 표의 변동성을 확인해 (표, 대표 변동성, 출처 표시)로 돌려준다. 끝내 못 구하면 어림값을 넣고 추정이라고 표시한다."""
    how = ""
    try:
        table, iv, how = _read_iv(table, fallback_iv, spot, expiry)
    except Exception:  # 야후 표의 모양이 바뀌어도 화면은 떠야 한다. 이때는 아래에서 어림값을 넣고 추정이라고 적는다
        pass
    if how == "yahoo":
        return table, iv, dict(LIVE_TAG)
    if how:
        note = "옵션 가격으로 계산" + ("" if how == "price" else "했지만 거래가 드물어 부정확")
        return table, iv, {**LIVE_TAG, "source": f"야후 옵션 · 변동성은 {note}", "iv_how": how, **({} if how == "price" else {"iv_est": True})}
    iv_s, iv_l, note = _guess_iv(symbol, hv20)
    iv = iv_l if get_dte(expiry) > 20 else iv_s
    return table.assign(c_iv=iv, p_iv=iv), iv, {**LIVE_TAG, "source": f"야후 옵션 · 변동성은 {note}으로 추정", "iv_est": True}


def _make_entry(symbol: str, chains: dict, state: str, spot: float, ts: float, hv20: float | None) -> dict | None:
    (s_exp, s_tab, s_iv), (l_exp, l_tab, l_iv) = chains["s"], chains["l"]
    if state == "live":
        s_tab, s_iv, s_tag = _live_chain(symbol, s_tab, s_iv, spot, s_exp, hv20)
        l_tab, l_iv, l_tag = _live_chain(symbol, l_tab, l_iv, spot, l_exp, hv20)
        if s_tag.get("iv_est") or l_tag.get("iv_est"):  # 한쪽만 어림해도 급락 비율·하루 움직임이 함께 흔들린다
            s_tag["iv_est"] = l_tag["iv_est"] = True
    else:
        s_tag = l_tag = {
            "source": f"OCC 공식 미결제약정 (전 거래일 결제 기준) · {chains['iv_note']}으로 추정",
            "opt_state": "occ", "iv_est": True,
        }
    sr = _analyze_chain(s_tab, s_iv, spot, s_exp, False, s_tag)
    lr = _analyze_chain(l_tab, l_iv, spot, l_exp, True, l_tag) if l_exp != s_exp else sr
    if not sr or not lr:
        return None
    return {"state": state, "ts": ts, "when": kst_text(ts), "spot": spot, "short": sr, "long": lr, "chains": chains, "plan": make_price_plan(sr, lr, spot)}


def _ask_options(symbol: str, spot: float, hv20: float | None) -> dict | None:
    """① 야후 → ② OCC. 막힌 곳은 쉬게 하고, 받은 곳의 값을 돌려준다."""
    store, why, occ_why, now = _market_store(), "rest", "rest", time.time()
    if not _resting("yahoo_opt"):
        chains, why = _yahoo_chains(symbol)
        entry = _make_entry(symbol, chains, "live", spot, now, hv20) if chains else None
        if entry:
            if not entry["short"].get("iv_est"):  # 어림값이 '야후 변동성'으로 둔갑하지 않게 한다
                store["iv"][symbol] = {"ts": now, "s": entry["short"]["atm_iv"] / 100.0, "l": entry["long"]["atm_iv"] / 100.0}
            store["fail"].pop(symbol, None)
            store["empties"] = 0
            return entry
        why = "empty" if why == "ok" else why
        if why in ("blocked", "error"):
            _rest("yahoo_opt", YAHOO_REST_SEC if why == "blocked" else 60)
    if not _resting("occ"):
        chains, occ_why = _occ_chains(symbol, hv20)
        entry = _make_entry(symbol, chains, "occ", spot, now, hv20) if chains else None
        if entry:
            if why == "empty":  # 옵션이 있는 종목인데 야후가 빈손으로 답했다 = 사실상 막힘
                _rest("yahoo_opt", YAHOO_REST_SEC)
            store["fail"].pop(symbol, None)
            return entry
        if occ_why in ("blocked", "error"):
            _rest("occ", OCC_REST_SEC if occ_why == "blocked" else 120)
    if why == "empty" and occ_why in ("blocked", "error", "rest"):
        store["empties"] = store.get("empties", 0) + 1
        if store["empties"] >= 3:  # OCC로 확인할 수 없는데 야후가 연달아 빈손이면 사실상 막힌 것
            _rest("yahoo_opt", YAHOO_REST_SEC)
            store["empties"] = 0
    # 다시 물어볼 시각: 막힌 거면 10분 뒤, 둘 다 답했는데 쓸 만한 값이 없으면 다음 업데이트 때
    thin = why == "empty" and occ_why in ("ok", "thin")
    store["fail"][symbol] = (next_data_change()[0] or now + 86400) if thin else now + YAHOO_REST_SEC
    if occ_why == "none" and why in ("empty", "rest"):
        return {"state": "none", "ts": now, "when": kst_text(now), "spot": spot}
    return None


# ---------- GitHub가 정해진 시각에 받아 둔 값 ----------
def pack(x):
    """옵션 지도 한 종목을 글자(JSON)로 저장할 수 있는 모양으로 바꾼다."""
    if isinstance(x, pd.DataFrame):
        return {"_df": {str(c): pack(x[c].tolist()) for c in x.columns}, "_ix": pack(x.index.tolist())}
    if isinstance(x, dict):
        return {str(k): pack(v) for k, v in x.items()}
    if isinstance(x, tuple):
        return {"_tu": [pack(v) for v in x]}
    if isinstance(x, list):
        return [pack(v) for v in x]
    return x.item() if isinstance(x, np.generic) else x


def unpack(x):
    if isinstance(x, dict):
        if "_df" in x:
            return pd.DataFrame(x["_df"], index=x["_ix"])
        if "_tu" in x:
            return tuple(unpack(v) for v in x["_tu"])
        return {k: unpack(v) for k, v in x.items()}
    return [unpack(v) for v in x] if isinstance(x, list) else x


def load_snapshot() -> dict | None:
    """저장값 묶음. 이번 업데이트 것을 받을 때까지만 5분에 1번 확인하고, 실패하면 전에 받은 것을 그대로 둔다."""
    store, now = _market_store(), time.time()
    box = store["snap"]
    if (box["data"] or {}).get("mark", 0) >= last_data_change() and not (box["data"] or {}).get("missing"):
        return box["data"]
    with store["opt_lock"]:
        if now - box["tried"] < SNAP_TRY_SEC:
            return box["data"]
        box["tried"] = now
        try:
            with urllib.request.urlopen(urllib.request.Request(SNAP_URL, headers={"User-Agent": "option-radar"}), timeout=6) as resp:
                data = json.loads(gzip.decompress(resp.read(20_000_000)))
            if data.get("form") == store["form"]:  # 옵션표 형식이 다른 버전에서 만든 값은 쓰지 않는다
                box["data"] = data
        except Exception:
            pass
    return box["data"]


def adopt_snapshot(symbols: list[str]):
    """앱을 처음 여는 시각과 상관없이, 정해진 시각에 받아 둔 야후 값과 OCC 표를 먼저 쓴다. 없으면 예전처럼 앱이 직접 묻는다."""
    data = load_snapshot()
    if not data:
        return
    store, mark = _market_store(), last_data_change()
    with store["opt_lock"]:
        for sym in symbols:
            try:
                raw = data["entries"].get(sym)
                if raw and raw["ts"] >= mark and entry_state(store["opt"].get(sym)) != "live":
                    e = unpack(raw)
                    iv = {"ts": e["ts"], "s": e["short"]["atm_iv"] / 100.0, "l": e["long"]["atm_iv"] / 100.0}
                    tables = {(sym, exp): {"ts": e["ts"], "table": (table, v)} for exp, table, v in (e["chains"]["s"], e["chains"]["l"])}
                    if e["state"] != "live" or not {"when", "spot", "plan"} <= set(e):
                        raise KeyError(sym)
                    store["opt"][sym] = e  # 빠진 칸이 없는지 위에서 다 읽어 본 뒤에 넣는다
                    store["chain"].update(tables)
                    if not e["short"].get("iv_est"):
                        store["iv"][sym] = iv
                    store["fail"].pop(sym, None)
                raw, hit = data["occ"].get(sym), store["occ"].get(sym)
                if raw and raw["ts"] >= mark and (not hit or hit["ts"] < mark):
                    store["occ"][sym] = {"ts": raw["ts"], "df": unpack(raw["df"]), "status": "ok" if raw["df"] else "none"}
            except (KeyError, TypeError, ValueError, AttributeError):  # 한 종목이 깨져 있어도 나머지는 쓴다
                continue


def pile_changes(symbol: str) -> tuple[dict, str]:
    """하루 새 늘고 준 미결제약정: {만기: 행사가별 표}, 비교한 날짜. 이틀치가 없으면 ({}, '')"""
    d = (_market_store()["snap"]["data"] or {}).get("delta") or {}
    rows = (d.get("by") or {}).get(symbol)
    if not rows or (datetime.now(US_TZ).date() - date.fromisoformat(d["to"])).days > 5:
        return {}, ""
    day = lambda x: f"{int(x[5:7])}/{int(x[8:10])}"
    return {e: pd.DataFrame(v, columns=["strike", "c", "p"]) for e, v in rows.items()}, f"{day(d['from'])}→{day(d['to'])}"


def pile_volumes(symbol: str) -> tuple[dict, str]:
    """마지막으로 끝난 장의 거래량: {만기: 행사가별 표}, 그날 '12/29'. 마감 업데이트 때 GitHub가 받아 둔 것만 쓴다."""
    v = (_market_store()["snap"]["data"] or {}).get("vol") or {}
    rows = (v.get("by") or {}).get(symbol)
    if not rows or (datetime.now(US_TZ).date() - date.fromisoformat(v["day"])).days > 5:
        return {}, ""
    return {e: pd.DataFrame(x, columns=["strike", "c", "p"]) for e, x in rows.items()}, f"{int(v['day'][5:7])}/{int(v['day'][8:10])}"


def occ_retry_ok(symbol: str) -> bool:
    """OCC 값인 종목을 야후에 자동으로 다시 물어도 되는지: 마지막으로 물은 지 30분이 지났고, 이번 업데이트에서 3번을 넘지 않았을 때."""
    store, mark, now = _market_store(), last_data_change(), datetime.now(US_TZ)
    e = store["opt"].get(symbol)
    if entry_state(e) != "occ":
        return False
    if us_market_open(now) and mark < now.replace(hour=9, minute=30, second=0, microsecond=0).timestamp():
        return False  # 개장 직후 값은 튀므로 장중 업데이트 시각까지 기다린다
    a = store["again"].get(symbol) or {}
    n, last = (a["n"], a["ts"]) if a.get("mark") == mark else (0, 0.0)
    return n < OCC_RETRY_MAX and time.time() - max(last, e["ts"]) >= OCC_RETRY_SEC


def get_options(symbol: str, spot: float | None, hv20: float | None, mode: str = "peek") -> dict | None:
    """옵션 지도 한 종목. mode: peek = 저장된 것만 / need = 없거나 오래됐으면 받기 / retry = OCC 값이면 야후도 다시 시도
    / again = 자동 재시도. 야후 값을 받았을 때만 바꾸고, 못 받으면 고정해 둔 OCC 값을 그대로 둔다"""
    store = _market_store()
    if mode == "again" and spot:
        with store["opt_lock"]:
            if occ_retry_ok(symbol):  # 여러 기기가 동시에 열어도 한 번만 묻도록 잠근 뒤에 다시 확인한다
                a, mark = store["again"].get(symbol) or {}, last_data_change()
                store["again"][symbol] = {"mark": mark, "n": (a["n"] if a.get("mark") == mark else 0) + 1, "ts": time.time()}
                new = None if _resting("yahoo_opt") else _ask_options(symbol, spot, hv20)
                if new and new["state"] == "live":
                    store["opt"][symbol] = new
        return store["opt"].get(symbol)
    if mode != "peek" and spot:
        with store["opt_lock"]:
            e = store["opt"].get(symbol)
            done = bool(e) and option_fresh(e["ts"]) and (e["state"] != "occ" or mode == "need" or bool(_resting("yahoo_opt")))
            if not done and (mode == "retry" or time.time() > store["fail"].get(symbol, 0.0)):
                new = _ask_options(symbol, spot, hv20)
                if new:
                    store["opt"][symbol] = new
    # 바닥·천장·주의선·예상 범위·검토가는 받을 때 주가로 한 번 정하고 다음 업데이트까지 고정한다. 주가를 따라 다시 고르면
    # 바닥을 깨고 내려가도 더 아래 가격이 새 바닥이 돼서, 많이 빠질수록 멀쩡해 보인다 (v8.1까지의 문제).
    return store["opt"].get(symbol)


def entry_state(e: dict | None) -> str:
    """live / occ = 지금 유효한 값, prev = 이전 스캔값, none = 옵션 없는 종목, '' = 값 없음"""
    if not e:
        return ""
    if e["state"] == "none":
        return "none" if e["ts"] >= last_data_change() else ""
    if option_fresh(e["ts"]) or e["ts"] >= last_data_change():
        return e["state"]
    return "prev" if time.time() - e["ts"] < OPTION_KEEP_DAYS * 86400 else ""


def analyze_horizon(symbol: str, spot: float, expiry: str, wide: bool = False, listed: bool = False, hv20: float | None = None) -> dict | None:
    """전문가 차트용: 만기 하나만 계산. 야후가 쉬는 중이면 OCC 표를 쓴다 (추가 요청 없음). 목록 종목은 만기마다 업데이트 시각 사이에 한 번만 묻는다."""
    e = _market_store()["opt"].get(symbol) or {}
    if e.get("state") != "occ" and not _resting("yahoo_opt"):
        table, why = _yahoo_chain(symbol, expiry, listed=listed)
        if table is not None:
            got, iv, tag = _live_chain(symbol, *table, spot, expiry, hv20)
            return _analyze_chain(got, iv, spot, expiry, wide, tag)
        if why == "blocked":
            _rest("yahoo_opt", YAHOO_REST_SEC)
    df = (_market_store()["occ"].get(symbol) or {}).get("df")
    if df is None:
        return None
    iv_s, iv_l, _ = _guess_iv(symbol, None)
    table = _occ_chain(df, expiry, iv_l if wide or get_dte(expiry) > 20 else iv_s)
    return _analyze_chain(table[0], table[1], spot, expiry, wide, {"source": "OCC", "opt_state": "occ", "iv_est": True}) if table else None


def expiry_piles(symbol: str) -> tuple[list[dict], str]:
    """만기별로 콜·풋 미결제약정이 얼마나, 어느 가격에 가장 많이 쌓였는지. OCC 표 1장(종목당 하루 1–2번)에 모든 만기가 들어 있다.
    OCC가 안 되면 이미 받아 둔 단기·중장기 만기만 쓴다."""
    store, now = _market_store(), datetime.now(US_TZ)
    chains = (store["opt"].get(symbol) or {}).get("chains") or {}
    mine = {chains[k][0]: chains[k][1] for k in ("s", "l") if k in chains}
    with store["opt_lock"]:
        hit = store["occ"].get(symbol)
        df, why = hit["df"] if hit else None, "rest"
        if not (_resting("occ") and (not hit or hit["ts"] < last_data_change())):
            df, why = _occ_table(symbol)
            if why in ("blocked", "error"):
                _rest("occ", OCC_REST_SEC if why == "blocked" else 120)
    first = (now.date() + timedelta(days=1 if now.hour >= 16 else 0)).isoformat()  # 오늘 만기는 장이 끝나면 뺀다
    if df is not None:
        near = df[(df["expiry"] >= first) & (df["expiry"] <= (now.date() + timedelta(days=PILE_MAX_DTE)).isoformat())]
        total = near.assign(n=near["c_oi"] + near["p_oi"]).groupby("expiry")["n"].sum()
        days = sorted(e for e in total.index if total[e] > 0)
        keep = days[:PILE_NEAR]
        far = [e for e in total.sort_values(ascending=False).index if e in days and e not in keep]
        keep = keep + ([e for e in mine if e in far] + [e for e in far if e not in mine])[:PILE_FAR]
        tables, src = {e: near[near["expiry"] == e] for e in keep}, "occ"
    else:
        days = [x for x in chains.get("exps", []) if x >= first]
        for e in this_week(days, now.date())[:3]:  # 이번 주 만기는 야후에서라도 받는다
            if e not in mine and why != "none" and not _resting("yahoo_opt"):
                got, y_why = _yahoo_chain(symbol, e, listed=True)
                if got:
                    mine[e] = got[0]
                elif y_why == "blocked":
                    _rest("yahoo_opt", YAHOO_REST_SEC)
        tables, src = {e: t for e, t in mine.items() if e >= first}, "none" if why == "none" else "part"
    rows = []
    for e in sorted(tables):
        t = tables[e]
        c, p = float(t["c_oi"].sum()), float(t["p_oi"].sum())
        if c + p <= 0:
            continue
        rows.append({"expiry": e, "table": t})
    soon = this_week([x["expiry"] for x in rows], now.date())
    for n, x in enumerate(rows):
        day = date.fromisoformat(x["expiry"])
        x["left"] = (day - now.date()).days
        x["near"] = src == "occ" and n < PILE_NEAR or x["expiry"] in soon
        x["last"] = x["expiry"] == soon[-1] and day.isocalendar()[:2] == now.date().isocalendar()[:2]  # 이번 주 마지막 만기 (휴장이면 목요일)
    return rows, src


def this_week(days: list[str], today) -> list[str]:
    """이번 주에 끝나는 만기 전부. 이번 주 만기가 다 지났으면 가장 가까운 다음 만기가 있는 주의 만기 전부."""
    if not days:
        return []
    first = date.fromisoformat(days[0])
    end = (max(first, today) + timedelta(days=6 - max(first, today).weekday())).isoformat()
    return [e for e in days if e <= end]


def pile_tops(t: pd.DataFrame, side: str, n: int) -> list[tuple[float, int]]:
    """가장 많이 쌓인 가격 n개."""
    return [(float(a), int(b)) for a, b in t.nlargest(n, side)[["strike", side]].itertuples(index=False) if b > 0]


def pile_earn_html(symbol: str, rows: list[dict]) -> tuple[int, str]:
    """만기 표에 끼워 넣을 실적 발표 줄과 자리(몇 번째 만기 앞). 표의 만기 안에 실적이 없으면 (-1, '')."""
    day, sure = next_earn_day(symbol)
    if not day:
        return -1, ""
    kr, known = earn_kr(symbol, day)
    live = ((_market_store()["est"].get(symbol) or {}).get("data") or {})
    after = symbol in AFTER_CLOSE or (known and live.get("slot") == "after")
    at = next((i for i, x in enumerate(rows) if x["expiry"] > day or (x["expiry"] == day and not after)), -1)  # 장 마감 뒤 발표면 그날 만기는 실적 전에 끝난다
    if at < 0:
        return -1, ""
    d = date.fromisoformat(day)
    us = f"미국 {d.month}/{d.day}({'월화수목금토일'[d.weekday()]})"
    when = f"한국 {kr} 새벽 · {us} 장 마감 뒤" if after else f"한국 {kr} · {us} 개장 전" if known else f"{us} · 발표 시각 미확인"
    gap = "장 마감 뒤 실적이라 이날 끝나는 월·수 만기는 만들지 않습니다. " if sure and after and d.weekday() in (0, 2) and all(x["expiry"] != day for x in rows) and any(date.fromisoformat(x["expiry"]).weekday() in (0, 2) for x in rows) else ""
    edge, bg, col = ("solid #38bdf8", "rgba(56,189,248,0.14)", "#7dd3fc") if sure else ("dashed #64748b", "transparent", "#cbd5e1")
    return at, (
        f'<div style="padding:8px 10px; margin:8px 0; border:1px {edge}; border-radius:8px; background:{bg}; font-size:13px; line-height:1.55;">'
        f'<div style="display:flex; justify-content:space-between; font-weight:700; color:{col};"><span>📢 실적 발표</span><span>{"확정" if sure else "예상일"}</span></div>'
        f'<div>{when}</div><div style="color:#94a3b8; font-size:12px;">{gap}아래 만기부터 실적 반응이 들어갑니다.</div></div>'
    )


def piles_html(rows: list[dict], spot: float, earn: tuple[int, str] = (-1, ""), grew: dict | None = None, vols: dict | None = None, vol_day: str = "") -> str:
    count = lambda n: f"{n / 10000:,.1f}만" if n >= 10000 else f"{n:,}"
    day_txt = lambda d: f"{d.month}/{d.day}({'월화수목금토일'[d.weekday()]})"

    def where(tops, name, color, many):
        if not tops:
            return f'<span style="color:#94a3b8;">{name} 없음</span>'
        cell = lambda k, n: f'<b style="color:{color};">${k:,.10g}</b> <span style="color:#94a3b8;">({f"{(k / spot - 1) * 100:+.0f}%".replace("-0%", "0%").replace("+0%", "0%")} · {count(n)})</span>'
        if not many:
            return f'<span style="color:{color};">{name}</span> ' + cell(*tops[0])
        return f'<div style="color:{color}; font-weight:700;">{name}</div>' + "".join(f"<div>{i}. {cell(k, n)}</div>" for i, (k, n) in enumerate(tops, 1))

    def moved(expiry: str, reach: float) -> str:
        """하루 새 늘고 준 양 한 줄. 100계약이 안 되는 변화는 적지 않는다."""
        t = (grew or {}).get(expiry)
        if t is None:
            return ""
        t = t[(t["strike"] - spot).abs() <= spot * reach]
        cells = []
        for k, name, color in (("c", "콜", "#4ade80"), ("p", "풋", "#f87171")):
            total = int(t[k].sum()) if len(t) else 0
            top = t.loc[t[k].idxmax()] if len(t) else None
            sign = "+" if total > 0 else "-" if total < 0 else ""
            best = f' · 최다 증가 <b style="color:{color};">${top["strike"]:,.10g}</b> (+{count(int(top[k]))})' if top is not None and top[k] >= 100 else ""
            if best or abs(total) >= 100:
                cells.append(f'<div><span style="color:{color};">{name}</span> {sign}{count(abs(total))}{best}</div>')
        return f'<div style="margin-top:5px; padding:4px 8px; border-left:3px solid #64748b; font-size:12.5px; line-height:1.55; color:#cbd5e1;"><b>🆕 하루 새</b>{"".join(cells)}</div>' if cells else ""

    def busy(expiry: str, reach: float) -> str:
        """마지막 장에서 거래가 많았던 가격 (콜·풋 3개씩)"""
        t = (vols or {}).get(expiry)
        if t is None:
            return ""
        t = t[(t["strike"] - spot).abs() <= spot * reach]
        cells = [where(pile_tops(t, k, 3), name, color, True) for k, name, color in (("c", "콜", "#4ade80"), ("p", "풋", "#f87171"))]
        return f'{label(f"📊 {vol_day} 장에서 거래 많은 가격")}<div style="display:flex; gap:4px 14px; font-size:13px; line-height:1.6;"><div style="flex:1 1 40%;">{cells[0]}</div><div style="flex:1 1 40%;">{cells[1]}</div></div>'

    label = lambda text: f'<div style="font-size:12.5px; color:#cbd5e1; font-weight:700; margin-top:6px;">{text}</div>'

    def one(r) -> str:
        big = r["near"]
        day, reach = date.fromisoformat(r["expiry"]), 0.20 if r["left"] <= 7 else 0.40
        near = r["table"][(r["table"]["strike"] - spot).abs() <= spot * reach]  # 주가에서 너무 먼 가격은 만기까지 닿을 일이 거의 없어 비율과 순위에서 뺀다
        n_c, n_p = float(near["c_oi"].sum()), float(near["p_oi"].sum())
        if n_c + n_p <= 0:
            return ""
        c = round(n_c / (n_c + n_p) * 100)
        who, col = ("비슷함", "#cbd5e1") if 45 <= c <= 55 else (f"콜 우세 {c}%", "#4ade80") if c > 55 else (f"풋 우세 {100 - c}%", "#f87171")
        left = "오늘" if r["left"] == 0 else f"{r['left']}일 남음"
        tops = [where(pile_tops(near, k, 3 if big else 1), name, color, big) for k, name, color in (("c_oi", "콜", "#4ade80"), ("p_oi", "풋", "#f87171"))]
        shut = datetime(day.year, day.month, day.day, 16, tzinfo=US_TZ).astimezone(KST)
        shut_txt = f"한국 {day_txt(shut)} {shut:%H:%M} 마감"
        head = f'<div style="font-size:12px; color:#fbbf24; font-weight:700; margin-bottom:3px;">⏰ 이번 주 마지막 만기 <span style="color:#cbd5e1; font-weight:400;">· {shut_txt}</span></div>' if r["last"] else ""
        tag = f' <span style="color:#94a3b8; font-size:12px; font-weight:400;">{left}' + (f" · {shut_txt.removesuffix(' 마감')}" if big and not r["last"] else "") + "</span>"
        box = "padding:10px; margin-bottom:8px; border:1px solid #f59e0b; border-radius:8px; background:rgba(245,158,11,0.10);" if r["last"] else "padding:9px 0; border-top:1px solid #334155;"
        wide = "flex:1 1 40%;" if big else ""
        return (
            f'<div style="{box}">{head}'
            f'<div style="display:flex; justify-content:space-between; font-size:14px; font-weight:700;"><span>미국 {day_txt(day)}{tag}</span><span style="color:{col}; white-space:nowrap;">{who}</span></div>'
            f'<div style="display:flex; height:6px; border-radius:3px; overflow:hidden; margin:6px 0;"><div style="width:{c}%; background:#22c55e;"></div><div style="width:{100 - c}%; background:#ef4444;"></div></div>'
            f'{busy(r["expiry"], reach) if big else ""}{label("📦 남은 계약 많은 가격") if big else ""}'
            f'<div style="display:flex; flex-wrap:wrap; gap:4px 14px; font-size:13px; line-height:1.6;"><div style="{wide}">{tops[0]}</div><div style="{wide}">{tops[1]}</div></div>{moved(r["expiry"], reach)}</div>'
        )
    part = lambda name, near: (lambda body: f'<div style="font-size:12.5px; color:#cbd5e1; font-weight:700; margin:10px 0 6px;">{name}</div>{body}' if body else "")("".join((earn[1] if i == earn[0] else "") + one(r) for i, r in enumerate(rows) if r["near"] == near))
    return "<div>" + part("📅 가까운 만기 (날짜순)", True) + part("📦 그 뒤로 많이 쌓인 만기", False) + "</div>"


def source_status_text() -> str:
    """화면 맨 아래 진단 줄: 어디가 막혔는지, 몇 번 물었는지."""
    def one(name, who):
        until = _resting(who)
        return f"{name} 쉬는 중({kst_text(until, '%H:%M')}까지)" if until else f"{name} 정상"
    n = _market_store()["count"]
    snap = (_market_store()["snap"]["data"] or {}).get("saved")
    spare = f" · 자동 저장 {kst_text(snap, '%m/%d %H:%M')}" if snap else " · 자동 저장 없음"
    if find_secret("alpaca_key"):
        spare += " · Alpaca 키 오류" if _market_store().get("alpaca_bad") else f" · {one('Alpaca', 'alpaca')}"
    return (
        f"🔧 진단: {APP_VERSION} · {one('야후 시세', 'yahoo_px')} · {one('야후 옵션', 'yahoo_opt')} · {one('OCC', 'occ')}{spare}"
        f" · 서버 켠 뒤 물은 횟수 야후 {n['yahoo']} / OCC {n['occ']} / 기사 {n['news']}"
    )


def make_hv_fallback_pair(spot: float, hv20: float | None, p: dict | None, day_high: float | None = None):
    vol = (hv20 / 100.0) if (hv20 and hv20 > 5.0) else 0.35
    em_s = spot * vol * math.sqrt(7.0 / 365.0)
    em_l = spot * vol * math.sqrt(30.0 / 365.0)
    s_pct = em_s / spot * 100.0
    l_pct = em_l / spot * 100.0
    base_common = {
        "source": "HV20 변동성 기반 임시 추정 (옵션 체인 미수신)",
        "opt_state": "hv_fallback",
        "price_live": True,
        "gap200": ma200_gap(p),
        "bars": (p or {}).get("bars", 0),
        "day_high": day_high if day_high is not None else spot,
        "low_liquidity": False,
        "tot_oi": 0,
        "atm_iv": vol * 100.0,
        "alert_line": None,
        "center": None,
        "net_gex": 0.0,
        "vol_pc": 0.0,
        "oi_pc": 0.0,
        "near_df": pd.DataFrame(),
    }
    short_r = {**base_common, "expiry": "단기 7일 추정", "dte": 7, "em_pct": s_pct, "em_low": spot - em_s, "em_high": spot + em_s, "floor": round(spot - em_s, 1), "ceil": round(spot + em_s, 1), "floor2": None, "ceil2": None}
    long_r = {**base_common, "expiry": "중기 30일 추정", "dte": 30, "em_pct": l_pct, "em_low": spot - em_l, "em_high": spot + em_l, "floor": round(spot - em_l, 1), "ceil": round(spot + em_l, 1), "floor2": None, "ceil2": None}
    return short_r, long_r


def make_fallback_pair(symbol: str, live_price: dict | None, last_good: tuple | None = None):
    price_live = bool(live_price and "spot" in live_price)
    chg_pct = live_price["chg_pct"] if price_live else None
    day_high = live_price.get("day_high", live_price["spot"]) if price_live else None
    hv20 = live_price["hv20"] if price_live else None

    if last_good:
        prev_spot, prev_short, prev_long = last_good
        spot = live_price["spot"] if price_live else prev_spot
        short_r, long_r = dict(prev_short), dict(prev_long)
        for r in (short_r, long_r):
            r["opt_state"] = "prev"
            r["source"] = f"이전 스캔값 ({r.get('scan_time', '')})"
            r["em_low"] = spot * (1 - r["em_pct"] / 100)
            r["em_high"] = spot * (1 + r["em_pct"] / 100)
        price_note = f"이전 조회값 ({prev_short.get('scan_time', '')})"
    elif symbol in BASELINE_CHANNELS:
        b = BASELINE_CHANNELS[symbol]
        spot = live_price["spot"] if price_live else b["spot"]
        if day_high is None:
            day_high = b["spot"]
        tot_oi = int(b.get("tot_oi", 10000))
        low_liq = tot_oi < LOW_LIQ_OI_THRESHOLD
        em_s, em_l = b["iv"] * math.sqrt(7 / 365), b["iv"] * math.sqrt(30 / 365)
        short_r = {
            "source": f"저장 기준값 ({BASELINE_DATE} 마감)", "opt_state": "saved",
            "low_liquidity": low_liq, "tot_oi": tot_oi,
            "expiry": "단기(1–2주)", "dte": 7, "atm_iv": b["iv"],
            "em_pct": em_s, "em_low": spot * (1 - em_s / 100), "em_high": spot * (1 + em_s / 100),
            "ceil": b["s_ce"], "ceil2": b["l_ce"], "floor": b["s_fl"], "floor2": b["l_fl"],
            "alert_line": b["al"], "center": b["center"],
            "net_gex": 1.0 if spot >= b["al"] else -1.0, "vol_pc": b["oi_pc"], "oi_pc": b["oi_pc"],
            "near_df": pd.DataFrame(),
        }
        long_r = {
            "source": f"저장 기준값 ({BASELINE_DATE} 마감)", "opt_state": "saved",
            "low_liquidity": low_liq, "tot_oi": tot_oi,
            "expiry": "중장기(1–3개월)", "dte": 30, "atm_iv": b["iv"],
            "em_pct": em_l, "em_low": spot * (1 - em_l / 100), "em_high": spot * (1 + em_l / 100),
            "ceil": b["l_ce"], "ceil2": None, "floor": b["l_fl"], "floor2": None,
            "alert_line": b["al"], "center": b["center"],
            "net_gex": 1.0 if spot >= b["al"] else -1.0, "vol_pc": b["oi_pc"], "oi_pc": b["oi_pc"],
            "near_df": pd.DataFrame(),
        }
        price_note = f"{BASELINE_DATE} 저장값"
    else:
        if price_live:
            spot = live_price["spot"]
            short_r, long_r = make_hv_fallback_pair(spot, hv20, live_price, day_high=day_high)
            return spot, chg_pct, hv20, short_r, long_r
        return None, None, None, None, None

    for r in (short_r, long_r):
        r["price_live"] = price_live
        r["price_note"] = price_note
        r["gap200"], r["bars"] = ma200_gap(live_price) if price_live else None, live_price.get("bars", 0) if price_live else 0
        r["day_high"] = day_high if day_high is not None else spot
    return spot, chg_pct, hv20, short_r, long_r


def options_due(tickers: list[str], price_map: dict) -> list[str]:
    """자동 업데이트할 종목: 업데이트 시각(장 시작 45분 후·마감 후)이 지났는데 아직 새 값이 없는 것."""
    store = _market_store()
    if _resting("yahoo_opt") and _resting("occ"):
        return []
    return [
        s for s in dict.fromkeys(["QQQ"] + list(tickers))
        if isinstance(price_map.get(s), dict)
        and entry_state(store["opt"].get(s)) in ("", "prev")
        and time.time() > store["fail"].get(s, 0.0)
    ]


def occ_retry_due(tickers: list[str], price_map: dict) -> list[str]:
    """야후가 막혀 OCC로 받은 목록 종목 중 야후에 다시 물어볼 것."""
    if _resting("yahoo_opt"):
        return []
    return [s for s in dict.fromkeys(["QQQ"] + list(tickers)) if isinstance(price_map.get(s), dict) and occ_retry_ok(s)]


def update_options(symbols: list[str], price_map: dict, mode: str, slot, title: str):
    """한 종목씩 차례로 받는다. 중간에 메뉴를 옮겨도 받은 데까지는 남고, 남은 종목은 이어서 받는다."""
    store = _market_store()
    for i, sym in enumerate(symbols, 1):
        slot.info(f"🔄 {title} ({i}/{len(symbols)} {sym}). 끝나면 화면이 저절로 바뀝니다.")
        p, n0 = price_map[sym], store["count"]["yahoo"]
        get_options(sym, p["spot"], p.get("hv20"), mode)
        if store["count"]["yahoo"] > n0:
            time.sleep(0.2)
    slot.empty()


def build_watchlist_data(tickers: list[str], price_map: dict) -> dict:
    """종목별 (주가, 등락, HV20, 단기, 중장기). 저장된 옵션표에 지금 주가를 넣어 계산하며, 새로 묻지 않는다."""
    targets = list(dict.fromkeys(["QQQ"] + list(tickers)))
    out = {}
    for sym in targets:
        p = price_map.get(sym) if isinstance(price_map.get(sym), dict) else None
        e = get_options(sym, p["spot"] if p else None, p.get("hv20") if p else None)
        state = entry_state(e)
        if p and state in ("live", "occ"):
            stamp = {"scan_time": e["when"], "plan": e.get("plan"), "price_live": True, "gap200": ma200_gap(p), "bars": p.get("bars", 0), "day_high": p.get("day_high", p["spot"])}
            out[sym] = (p["spot"], p["chg_pct"], p.get("hv20"), {**e["short"], **stamp}, {**e["long"], **stamp})
        else:
            pair = make_fallback_pair(sym, p, last_good_of(sym, e, state))
            if pair[0] is not None:
                out[sym] = pair
    return out


def last_good_of(symbol: str, e: dict | None, state: str) -> tuple | None:
    """이전 스캔값. 저장값(BASELINE)보다 오래된 것은 쓰지 않는다."""
    if state not in ("live", "occ", "prev"):
        return None
    if symbol in BASELINE_CHANNELS and kst_text(e["ts"], "%Y-%m-%d") < BASELINE_DATE:
        return None
    stamp = {"scan_time": e["when"], "plan": e.get("plan")}
    return e["spot"], {**e["short"], **stamp}, {**e["long"], **stamp}


@st.cache_data(ttl=600, show_spinner=False)
def fetch_ticker_news(symbol: str, limit: int = 5) -> list[dict]:
    try:
        raw = yf.Ticker(symbol).news or []
        out = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            content = item.get("content") if isinstance(item.get("content"), dict) else item
            title = content.get("title") or item.get("title")
            if not title:
                continue
            prov = content.get("provider")
            pub = prov.get("displayName") if isinstance(prov, dict) else (item.get("publisher") or "Yahoo Finance")
            uobj = content.get("canonicalUrl") or content.get("clickThroughUrl")
            link = uobj.get("url") if isinstance(uobj, dict) else (item.get("link") or "")
            pdate = str(content.get("pubDate") or "")[:10]
            out.append({"title": title, "publisher": pub, "link": link, "date": pdate})
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


# ==================== 순수 HTML/CSS 이중 가격 지도 ====================
def _pct_pos(val: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 50.0
    return max(2.0, min(98.0, (val - lo) / (hi - lo) * 100.0))


def _render_single_gauge_row(title: str, sub: str, spot: float, r: dict, box_color: str, target_price: float | None, target_label: str, earn: str = "", lock: str = "") -> str:
    vals = [v for v in (spot, r["em_low"], r["em_high"], target_price) if v is not None and math.isfinite(v)]
    lo_raw, hi_raw = min(vals), max(vals)
    span = max(hi_raw - lo_raw, spot * 0.05)
    lo, hi = lo_raw - span * 0.08, hi_raw + span * 0.08
    p_spot = _pct_pos(spot, lo, hi)
    p_em_l, p_em_h = _pct_pos(r["em_low"], lo, hi), _pct_pos(r["em_high"], lo, hi)
    markers_html = [f'<div class="gauge-box" style="left:{p_em_l:.1f}%; width:{max(2.0, p_em_h - p_em_l):.1f}%; background:{box_color};"></div>']
    if target_price is not None:
        markers_html.append(f'<div class="gauge-dot" style="left:{_pct_pos(target_price, lo, hi):.1f}%; background:#38bdf8;" title="{target_label} ${target_price:,.1f}"></div>')
    markers_html.append(f'<div class="gauge-spot-pin" style="left:{p_spot:.1f}%;"></div>')
    markers_html.append(f'<div class="gauge-spot-tag" style="left:{max(16.0, min(84.0, p_spot)):.1f}%;">현재 ${spot:,.1f}</div>')
    name = "어림한 범위" if r.get("opt_state") == "hv_fallback" else "옵션이 보는 범위" + ("(추정)" if r.get("iv_est") else "")
    pills = [f'<span class="gpill">📊 {name} <b>${r["em_low"]:,.1f}–${r["em_high"]:,.1f}</b></span>']
    if target_price is not None:
        pills.append(f'<span class="gpill" style="border-color:#38bdf8;color:#7dd3fc;">🎯 {html.escape(target_label)} <b>${target_price:,.1f}</b></span>')
    if earn:
        pills.append(f'<span class="earn-tag" style="margin-top:0;">{html.escape(earn)}</span>')
    if lock:
        pills.append(f'<span class="lock-tag" style="margin-top:0;">{html.escape(lock)}</span>')
    return (
        f'<div class="gauge-row">'
        f'<div class="gauge-head"><span><b>{html.escape(title)}</b></span><span>{html.escape(sub)}</span></div>'
        f'<div class="gauge-track">{"".join(markers_html)}</div>'
        f'<div class="gauge-pills">{"".join(pills)}</div>'
        f'</div>'
    )


def render_dual_channel_html(symbol: str, spot: float, short_r: dict, long_r: dict, plan: dict | None) -> str:
    t1 = plan.get("t1") if plan else None
    t2 = plan.get("t2") if plan else None
    row_s = _render_single_gauge_row(f"⚡ 단기 ({until_text(short_r)})", f"±{short_r['em_pct']:.1f}%", spot, short_r, "rgba(56, 189, 248, 0.45)", t1, "1차 목표", earn_in_range(symbol, short_r), lockup_in_range(symbol, short_r))
    row_l = _render_single_gauge_row(f"🏔️ 중장기 ({until_text(long_r)})", f"±{long_r['em_pct']:.1f}%", spot, long_r, "rgba(168, 85, 247, 0.45)", t2, "2차 목표", earn_in_range(symbol, long_r), lockup_in_range(symbol, long_r))
    thin = '<div style="font-size:12.5px; color:#fbbf24; font-weight:700; margin:2px 0 6px 0;">⚠️ 옵션 거래가 얇아 예상 범위와 검토가의 신뢰도가 낮습니다</div>' if short_r.get("low_liquidity") and short_r.get("opt_state") != "hv_fallback" else ""
    return (
        f'<div class="gauge-wrap">'
        f'<div class="gauge-title">'
        f'<span>🗺️ {html.escape(symbol)} 옵션이 보는 범위</span>'
        f'<span style="font-size:11.5px; color:#94a3b8;">과거 10번 중 7번이 이 안에서 끝남 · 지지·저항 아님{" · 파란 점 = 내 목표가" if t1 or t2 else ""}</span>'
        f'</div>'
        f'{thin}{row_s}{row_l}'
        f'</div>'
    )


# ==================== 마감 기사: 제목에서 이유를 뽑아 그날 숫자와 맞춰 보기 ====================
NEWS_FEEDS = (  # 이름 · 기사 목록(RSS) · 그 언론사의 주소
    ("뉴시스", "https://www.newsis.com/RSS/international.xml", "newsis.com"),
    ("한국경제", "https://www.hankyung.com/feed/finance", "hankyung.com"),
    ("WSJ", "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain", "wsj.com"),
)
US_EARLY_CLOSE = {"2026-12-24", "2027-11-26"}  # 미국 동부 13:00에 끝나는 날
# 기사 목록은 하루쯤 지나면 사라져서, 이 파일을 올린 직후에도 보이도록 마지막 거래일 기사만 적어 둔다.
NEWS_BASE = {"2026-12-24": (
    {"src": "뉴시스", "ts": 1798138605.0, "title": "뉴욕증시, 미중 무역 휴전 연장에 상승 마감…'산타랠리' 기대감", "link": "https://www.newsis.com/view/NISX20261225_0003923834"},
    {"src": "한국경제", "ts": 1798136459.0, "title": "산타랠리 기대감…트럼프 \"수출 규제 법안 서명\" 발언에 반도체株 발목[월가 업&다운]", "link": "https://www.hankyung.com/article/202612251685i"},
    {"src": "WSJ", "ts": 1798136460.0, "title": "Trade Truce Helps Extend Stock Rally", "link": "https://www.wsj.com/finance/stocks/trade-truce-helps-extend-stock-rally-7bc092bb"},
    {"src": "WSJ", "ts": 1798137720.0, "title": "U.S. Stocks Climb as Santa Rally Window Opens", "link": "https://www.wsj.com/finance/stocks/u-s-stocks-climb-as-santa-rally-window-opens-1151efde"},
)}


def _news_window(day: str) -> tuple[float, float]:
    """그 거래일이 끝난 시각과 다음 거래일이 열리는 시각."""
    d = nxt = date.fromisoformat(day)
    close = datetime(d.year, d.month, d.day, 13 if day in US_EARLY_CLOSE else 16, tzinfo=US_TZ)
    while nxt == d or not _is_us_trading_day(nxt):
        nxt += timedelta(days=1)
    return close.timestamp(), datetime(nxt.year, nxt.month, nxt.day, 9, 30, tzinfo=US_TZ).timestamp()


def _read_feed(src: str, url: str, home: str) -> list[dict]:
    """언론사 RSS 하나를 읽어 제목·링크·시각만 남긴다."""
    req = urllib.request.Request(url, headers={
        "User-Agent": f"Mozilla/5.0 (compatible; option-radar/{APP_VERSION}; personal RSS reader)", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        raw = resp.read(4_000_000)
    raw = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    enc = re.search(rb"encoding=[\"']([\w-]+)", raw[:200])
    text = raw.decode(enc.group(1).decode() if enc else "utf-8", "replace")
    out = []
    for block in re.findall(r"<item\b[^>]*>(.*?)</item>", text, re.S):
        got = {}
        for name in ("title", "link", "pubDate"):
            m = re.search(rf"<{name}\b[^>]*>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{name}>", block, re.S)
            got[name] = html.unescape(m.group(1)).strip() if m else ""
        try:
            ts = parsedate_to_datetime(got["pubDate"]).timestamp()
        except (TypeError, ValueError):
            continue
        link = re.sub(r"^http:", "https:", got["link"])
        host = urllib.parse.urlsplit(link).hostname or "" if link.startswith("https://") else ""
        if got["title"] and (host == home or host.endswith("." + home)):
            out.append({"src": src, "ts": ts, "title": got["title"], "link": link})
    if not out:
        raise ValueError("기사 목록이 비어 있음")
    return out


def fetch_market_news(day: str) -> dict:
    """그 거래일 마감 기사. 마감 뒤 3시간은 15분, 그 뒤에는 1시간에 한 번만 다시 묻고, 다 찾으면 그날은 더 묻지 않는다.
    state: open 장이 끝나기 전 · ok 찾음 · wait 아직 없음 · late 늦게 열어 못 찾음 · down 연결 안 됨"""
    try:
        start, end = _news_window(day)
    except ValueError:
        return {"items": [], "start": 0.0, "state": "late"}
    store, now = _market_store(), time.time()
    if now < start:
        return {"items": [], "start": start, "state": "open"}
    box = store["news"].setdefault(day, {"items": {i["link"]: i for i in NEWS_BASE.get(day, ())}, "down": False})
    fresh = lambda: [i for i in list(box["items"].values()) if i["ts"] >= start - 600]
    is_wrap = lambda i: us_wrap_side(i["title"]) is not None if i["src"] == "WSJ" else news_kind(i["title"]) == "wrap"
    told = {i["src"] for i in fresh() if (is_wrap(i) if i["src"] == "WSJ" else news_kind(i["title"]) and news_reasons(i["title"]))}
    enough = len(told) == len(NEWS_FEEDS) or (told - {"WSJ"} and now > start + 3 * 3600)
    if not enough and now < end and not _resting("news") and store["news_lock"].acquire(blocking=False):
        try:
            _rest("news", 900 if now < start + 3 * 3600 else 3600)
            _count("news", len(NEWS_FEEDS))
            pool = ThreadPoolExecutor(max_workers=len(NEWS_FEEDS))
            jobs = [pool.submit(_read_feed, *feed) for feed in NEWS_FEEDS]
            pool.shutdown(wait=False)
            limit, alive = time.monotonic() + 7, 0
            for job in jobs:
                try:
                    got = job.result(timeout=max(0.1, limit - time.monotonic()))
                except Exception:
                    continue
                alive += 1
                box["items"].update({i["link"]: i for i in got if start - 12 * 3600 <= i["ts"] <= start + 5 * 3600 and (is_wrap(i) or news_kind(i["title"]) or is_chip_clue(i["title"]))})
            box["down"] = not alive
            for old in sorted(store["news"])[:-3]:
                store["news"].pop(old, None)
        finally:
            store["news_lock"].release()
    return {"items": list(box["items"].values()), "start": start, "state": "ok" if any(map(is_wrap, fresh())) else "down" if box["down"] else "wait" if now < start + 5 * 3600 else "late"}



# ---- 휴장일 뉴스 브리핑: 미국 증시가 쉬는 날에는 숫자 대신 그동안 나온 주요 기사만 모아 보여 준다 ----
HOLIDAY_KEEP = (r"미국|美|뉴욕|월가|연준|Fed|FOMC|파월|트럼프|백악관|관세|무역|수출\s?(?:통제|규제)|중국|中|반도체|엔비디아|AI|인공지능|빅테크|"
                r"유가|원유|국채|금리|달러|물가|인플레|고용|전쟁|휴전|이란|러시아|우크라|이스라엘|테슬라|애플|구글|알파벳|아마존|메타|"
                r"마이크로소프트|팔란티어|앤트로픽|스페이스\s?X|스페이스엑스|오픈AI|브로드컴|마이크론|아리스타|나스닥|S&P|다우")
HOLIDAY_DROP = r"코스피|코스닥|개미|국내\s?증시|삼성전자|하이닉스|부동산|아파트|청약|국민연금|부고|인사\]|\[포토|\[사진|\[영상|\[그래픽"
WATCH_NAMES = {
    "NVDA": r"엔비디아|nvidia", "GOOGL": r"구글|알파벳|google|alphabet", "AMZN": r"아마존|amazon", "META": r"메타|\bmeta\b",
    "PLTR": r"팔란티어|palantir", "ANT": r"앤트로픽|anthropic", "SPCX": r"스페이스\s?X|스페이스엑스|spacex", "ANET": r"아리스타|arista",
    "QQQ": r"나스닥|nasdaq", "MSFT": r"마이크로소프트|microsoft", "MU": r"마이크론|micron", "TSLA": r"테슬라|tesla", "AAPL": r"애플|apple",
    "AVGO": r"브로드컴|broadcom", "SPY": r"S&P|에스앤피",
}
HOLIDAY_FETCH_SEC = 1800


def holiday_view() -> bool:
    """미국 날짜로 오늘이 거래일이 아니면(주말·공휴일) 휴장일 화면."""
    return not _is_us_trading_day(datetime.now(US_TZ).date())


def next_open_ts() -> float:
    d = datetime.now(US_TZ).date() + timedelta(days=1)
    while not _is_us_trading_day(d):
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, 9, 30, tzinfo=US_TZ).timestamp()


def fetch_holiday_news(since: float) -> dict:
    """지난 거래일 마감 뒤 나온 기사. 30분에 한 번까지만 3곳을 읽는다. state: ok · down"""
    store, now = _market_store(), time.time()
    box = store.setdefault("holiday_news", {"items": {}, "ts": 0.0, "down": False})
    if now - box["ts"] >= HOLIDAY_FETCH_SEC and store["news_lock"].acquire(blocking=False):
        try:
            box["ts"] = now
            _count("news", len(NEWS_FEEDS))
            pool = ThreadPoolExecutor(max_workers=len(NEWS_FEEDS))
            jobs = [pool.submit(_read_feed, *feed) for feed in NEWS_FEEDS]
            pool.shutdown(wait=False)
            limit, alive = time.monotonic() + 7, 0
            for job in jobs:
                try:
                    got = job.result(timeout=max(0.1, limit - time.monotonic()))
                except Exception:
                    continue
                alive += 1
                box["items"].update({i["link"]: i for i in got})
            box["down"] = not alive
            box["items"] = {k: v for k, v in box["items"].items() if v["ts"] >= now - 6 * 86400}  # 오래된 기사는 버린다
        finally:
            store["news_lock"].release()
    items = [i for i in box["items"].values() if i["ts"] >= since]
    return {"items": items, "state": "down" if box["down"] and not items else "ok", "ts": box["ts"]}


def _near_same(a: str, b: str) -> bool:
    """같은 매체의 거의 같은 제목(속보 → 종합)인지."""
    ga, gb = ({x[i:i + 2] for i in range(len(x) - 1)} for x in (re.sub(r"\W", "", s) for s in (a, b)))
    return bool(ga and gb) and len(ga & gb) / min(len(ga), len(gb)) >= 0.6


def holiday_digest(items: list[dict], watch: list[str]) -> tuple[list[dict], list[dict]]:
    """(관심 종목 관련, 시장·경제) 기사. 최신순, 같은 매체의 겹치는 제목은 하나만."""
    bare = lambda x: re.sub(r"^\s*\[(?:속보|단독|1보|2보)\]\s*", "", _clean_title(x["title"]))
    seen = []
    for i in sorted(items, key=lambda x: -x["ts"]):
        t = bare(i)
        if i["src"] != "WSJ" and (re.search(HOLIDAY_DROP, t) or not re.search(HOLIDAY_KEEP, t)):
            continue
        twin = next((k for k, s in enumerate(seen) if s["src"] == i["src"] and _near_same(t, bare(s))), None)
        if twin is None:
            seen.append(i)
        elif len(t) > len(bare(seen[twin])):  # 속보와 정리 기사가 겹치면 내용이 더 많은 제목을 남긴다
            seen[twin] = i
    mine, world = [], []
    for i in sorted(seen, key=lambda x: -x["ts"]):
        tags = [s for s in watch if s in WATCH_NAMES and re.search(WATCH_NAMES[s], bare(i), re.I)]
        (mine if [s for s in tags if s not in ("QQQ", "SPY")] else world).append({**i, "watch": tags})
    return mine[:8], world[:12]


def holiday_news_html(rows: list[dict]) -> str:
    return "".join(
        '<div style="margin:7px 0; line-height:1.5;">'
        + (f'<span class="earn-tag" style="margin:0 4px 0 0;">{" · ".join(r["watch"])}</span>' if r.get("watch") else "")
        + f'<a href="{html.escape(r["link"])}" target="_blank" rel="noopener" style="color:#e2e8f0; text-decoration:none; font-weight:600;">{html.escape(r["title"])} ↗</a> '
        f'<span style="color:#94a3b8; font-size:11.5px;">({html.escape(r["src"])}{" · 영문" if r["src"] == "WSJ" else ""} {kst_text(r["ts"], "%m/%d %H:%M")})</span></div>'
        for r in rows
    )

NEWS_UP = r"상승|급등|반등|강세|폭등|랠리|껑충|질주|선방|버텼|훈풍|신고가|최고치|최고가|↑"
NEWS_DOWN = r"하락|급락|약세|부진|폭락|발목|휘청|밀려|주춤|찬바람|흔들|털썩|후퇴|↓"
NEWS_MOVE = rf"{NEWS_UP}|{NEWS_DOWN}|혼조|출렁|보합|변동|숨\s?고르기"
NEWS_MOOD = r"우려|불안|부담|기대감?|경계감?|공포|안도감?|불확실성|충격|여파|쇼크|리스크|불투명|호재|악재"
NEWS_CHIP = r"(?:美\s?|미\s?)?(?:반도체|기술주|기술株|AI\s?(?:주|株|관련)|엔비디아|빅테크)"
NEWS_INDEX = r"뉴욕\s?증시|(?:美|미국?)\s?증시|나스닥|다우|S&P|3대\s?지수|주요\s?지수"
NEWS_OTHER = (r"코스피|코스닥|국내|삼성전자|닉스|환율|원[·/]달러|닛케이|항셍|상하이|토픽스|비트코인|개미|"
              r"(?:유럽|대만|일본|日|홍콩|中|중국|亞|아시아|한국|韓)\s?(?:증시|주식)|(?:美|미국?|뉴욕)\s?증시\s?(?:\S{2}\s)?(?:훈풍|한파|영향|여파)")
NEWS_EARLY = r"출발|개장|장\s?초반|장중|선물|시간외|프리마켓|이번\s?주|다음\s?주|주간|전망|눈앞"
_MOVE_ONLY = (r"(?:(?:美|미국?|뉴욕)\s?증시\s*,?\s*)?(?:일제히|동반|나란히|또|\S{1,3}\s?거래일\s?(?:연속|째)|[사나이]\S?흘?\s?연속)?\s*"
              r"(?:상승|하락|혼조|급락|급등|반등|약세|강세)세?로?\s*(?:마감|마쳐)?")


def _clean_title(title: str) -> str:
    t = re.sub(r"\((?:종합|상보|속보|\d보)[^)]*\)", " ", re.sub(r"[∙•‧･]", "·", title))
    return re.sub(r"\s+", " ", re.sub(r"[‘’“”\"'`]", "", t)).strip()


def _plain_words(why: str) -> str:
    """제목에 쓰는 한자 약자를 한글로."""
    for han, kor in (("株", "주"), ("美", "미국 "), ("中", "중국 "), ("日", "일본 "), ("英", "영국 "), ("獨", "독일 ")):
        why = why.replace(han, kor)
    return re.sub(r"\s*·\s*", "·", re.sub(r"\s+", " ", why)).strip(" ,·")


def _move_side(text: str) -> int:
    """처음 나오는 움직임 말이 오름이면 1, 내림이면 -1, 없거나 혼조면 0."""
    m = re.search(NEWS_MOVE, text)
    return 0 if not m else 1 if re.fullmatch(NEWS_UP, m.group()) else -1 if re.fullmatch(NEWS_DOWN, m.group()) else 0


NEWS_ASSET = r"유가|원유|WTI|브렌트|금리|국채|수익률|달러|환율|금값|공포\s?지수|변동성\s?지수|VIX|비트코인"
# 앞말의 뜻을 뒤집는 말: 우려 완화 · 기대 후퇴 · 휴전 결렬 · 관세 유예
_FADE_NOUN = r"완화|진정|해소|후퇴|약화|둔화|축소|소멸|반감|무산|불발|결렬|파기|실패|취소|철회|유예|연기(?!금)|지연|보류|해제|면제|종료|중단"
_FADE = _FADE_NOUN + r"|꺾|잦아|누그러|가라앉|(?<![소주방형공])식(?:어|자|으며|고)|덜(?:어|며|고)|털(?:어|며|고)|씻(?:어|고|은)"
_BAD = (r"우려|불안|부담|공포|충격|쇼크|리스크|긴장|악재|불확실|불투명|실망|규제|통제|강등|하향|매도|매파|긴축|빅스텝|충돌|침체|경계|거품|고평가|과열|논란|비관|회의론|위협|관세|낙폭|위축|"
        r"차익\s?실현|매물|난항|교착|갈등|대치|셧다운|파업|봉쇄|전쟁|공습|공격|침공|파산|부도|디폴트")
_GOOD = r"안도|호조|호실적|서프라이즈|호재|휴전|종전|협상|회담|타결|합의|체결|매수|비둘기|낙관|상향|부양|감세|산타"
_HIGH, _LOW = r"웃돈|웃돌|상회|돌파|최고|고공", r"밑돈|밑돌|하회|최저"


def _tone(why: str) -> int:
    """이유가 주가에 좋은 말이면 1, 나쁜 말이면 -1, 알 수 없으면 0. 앞에서부터 읽다가 뒤집는 말을 만나면 뜻을 뒤집는다."""
    total = 0
    for part in re.split(r"[·,]", why):
        low = bool(re.search(r"유가|금리|물가|국채|인플레|수익률|임금|관세|법인세|공포\s?지수|변동성\s?지수|VIX", part))  # 내리는 쪽이 좋은 것
        part = re.sub(r"공포\s?지수|변동성\s?지수", "VIX", part)
        both = bool(re.search(r"고용|소비|소매|일자리|(?<!물가)지표|달러(?!\s?돌파)|환율|금값", part))  # 강해도 약해도 해석이 갈리는 것
        side = 0
        for w in re.findall(rf"{_FADE}|{_BAD}|{_GOOD}|{_HIGH}|{_LOW}|기대|재점화|재부각|격화|악화|인상|인하|{NEWS_UP}|{NEWS_DOWN}", part):
            if re.fullmatch(_FADE, w):
                side = -side if side or w != "둔화" else 0 if both else 1 if low else -1
            elif w == "기대":
                side = side or 1
            elif w in ("재점화", "재부각", "격화", "악화"):
                side = side or -1
            elif w in ("인상", "인하"):
                side = (1 if w == "인하" else -1) if low else side
            elif re.fullmatch(_BAD, w):
                side = -1
            elif re.fullmatch(_GOOD, w):
                side = side if both else 1
            elif not both:
                up = 1 if re.fullmatch(_HIGH, w) else -1 if re.fullmatch(_LOW, w) else _move_side(w)
                side = up * (-1 if low else 1)
        total += side
    return (total > 0) - (total < 0)


def _clause_side(why: str, word: str, rest: str) -> int:
    """이유 뒤에 붙은 말의 방향. 지수나 반도체·기술주가 움직였을 때만 쓴다.
    '긴장 고조에 국제유가 급등', '불안 속 반등'은 그 이유로 주가가 올랐다는 말이 아니라서 0(이유의 좋고 나쁨으로 판단)."""
    who = rest[:re.search(NEWS_MOVE, rest).start()]
    if re.match(NEWS_CHIP, rest):
        return _move_side(rest)
    if re.search(NEWS_ASSET, who) or word.startswith("속") and _tone(why):
        return 0
    plain = re.sub(r"일제히|일제|동반|나란히|소폭|사상|역대|큰\s?폭|으로|다시|또|약|급|주가|시장|투자\s?심리|투심|하루|이틀|사흘|나흘|\S{1,3}\s?거래일|연속|째|만에|이상|넘게|대|[\d.,%\s]", "", who)
    return _move_side(rest) if not plain or re.search(r"지수|증시|나스닥|다우|S&P", who) or not _tone(why) else 0


def news_reasons(title: str) -> list[dict]:
    """제목이 말하는 이유만 뽑는다. why 이유 · conn 이어 주는 말 · chip 반도체·기술주 얘기인지 · side 그 부분의 방향.
    예: '뉴욕증시, 미중 무역 휴전 연장에 상승 마감…산타랠리 기대감' → 미중 무역 휴전 연장 / 산타랠리 기대감"""
    parts = [p.strip(" ,·:-") for p in re.split(r"…|\.{2,}|·{3}|⋯|—|;|\|", re.sub(r"\[[^\]]*\]", " ", _clean_title(title)))]
    out = []
    for i, part in enumerate(parts):
        p = re.sub(r"^(?:美|미국?|뉴욕)\s?증시\s*[,:]?\s*", "", part)
        got = None
        for m in re.finditer(r"(에도|에|으로|(?<=기대|우려|여파|완화|둔화)로|하며|(?<=\s)속에?|(?<=\s)앞두고|(?<=\s)딛고)(?=\s)", p):
            why, rest = p[:m.start()].strip(" ,"), p[m.end():].strip()
            if re.match(rf".{{0,30}}(?:{NEWS_MOOD})\s?후퇴", rest):  # '고용 충격에 금리인상 기대 후퇴'는 통째로 이유다
                break
            if 2 <= len(why) <= 42 and re.search(NEWS_MOVE, rest) and not re.search(rf"(?:만|초반|연말|막판|오전|오후|장중|하루|전날|이날|사상|역대)$|^(?:{NEWS_MOVE})세?$", why):
                word = m.group(1)
                conn = "앞두고" if word == "앞두고" else "에도" if word in ("에도", "딛고") else "속" if word.startswith("속") and not _tone(why) else "에"
                why = re.sub(r"(?<=[가-힣A-Z])[을를]$", "", why) if word in ("앞두고", "딛고") else why
                got = {"why": why, "conn": conn, "chip": bool(re.match(NEWS_CHIP, rest)), "side": _clause_side(why, word, rest)}
                break
        if not got:
            m = re.match(rf"(.{{2,40}}(?:{NEWS_MOOD}))(?:\s?({_FADE})|(?=\s|$|까지|도\s|[·,]))", p)
            tail = parts[i + 1] if i + 1 < len(parts) else ""
            if m:
                why, fade = m.groups()
                if fade:  # '우려 완화'까지 이유로 본다. '우려 덜며', '기대 꺾여'는 '우려 완화', '기대 후퇴'로 적는다
                    why += " " + (fade if re.fullmatch(_FADE_NOUN, fade) else "완화" if _tone(why) < 0 else "후퇴")
                head, mid, tail = why.partition("에 ")
                got = {"why": _with_and(head, tail) if mid else why, "conn": "에", "chip": False, "side": 0}
            elif i == 0 and 4 <= len(p) <= 32 and re.fullmatch(_MOVE_ONLY, tail) and not re.search(rf"\d%|{NEWS_MOVE}|(?:다|까|요|네|죠)$", p):
                got = {"why": p, "conn": "에", "chip": False, "side": _move_side(tail)}
        if got:
            got["why"] = _plain_words(got["why"])
            if got["why"] not in [x["why"] for x in out]:
                out.append(got)
    return out


def news_kind(title: str) -> str:
    """wrap: 뉴욕증시 마감 기사 · chip: 미국 반도체주가 왜 움직였는지 나온 기사 · '': 쓰지 않음"""
    t = _clean_title(title)
    if re.search(NEWS_OTHER, t) or not re.search(NEWS_MOVE + "|마감", t):
        return ""
    if re.search(NEWS_EARLY, t) and not re.search(r"마감|마쳐|브리핑\]", t):
        return ""
    if re.search(NEWS_INDEX, t):
        return "wrap"
    return "chip" if re.search(r"월가|美|미국|뉴욕", t) and any(r["chip"] and r["side"] for r in news_reasons(title)) else ""


def news_side(title: str) -> int:
    """제목이 말하는 지수 방향. 혼조이거나 알 수 없으면 0."""
    t = re.sub(r"\[[^\]]*\]", " ", _clean_title(title))
    if "혼조" in t:
        return 0
    for rx in (rf"({NEWS_UP}|{NEWS_DOWN})세?로?\s*(?:마감|마쳐)", rf"일제히[^…]{{0,8}}?({NEWS_UP}|{NEWS_DOWN})"):
        for m in re.finditer(rx, t):
            if not re.search(rf"(?:{NEWS_ASSET})[가이은는]?[\d.,%\s]*$", t[:m.start()]):  # '국제유가 급락 마감'은 지수 이야기가 아니다
                return _move_side(m.group(1))
    return 0


def _same_topic(a: str, b: str) -> bool:
    ga, gb = ({x[i:i + 2] for i in range(len(x) - 1)} for x in (re.sub(rf"\W|{NEWS_MOOD}", "", s) for s in (a, b)))
    return bool(ga and gb) and len(ga & gb) / min(len(ga), len(gb)) >= 0.3


# ---- 미국 매체(WSJ) 영어 제목은 주제만 알아본다: 한국 기사와 같은 이야기를 하는지 맞춰 보는 용도 ----
_KR_TECH = r"AI|반도체|엔비디아|기술[주株·]|빅테크|오라클|젠슨"
NEWS_THEMES = (  # 이름 · 영어 제목에서 찾을 말 · 한국 제목에서 찾을 말
    ("무역", r"\btariffs?\b|\btruce\b|\btrade (?:war|deal|talks?|tensions?|fears?|pact)|\bexport[- ](?:bill|curbs?|controls?|ban|rules?)", r"무역|관세|휴전|수출\s?(?:통제|규제)"),
    ("반도체", r"\bchips?\b|semiconductor|nvidia", _KR_TECH),
    ("AI", r"\bAI\b|openai", _KR_TECH),
    ("기술주", r"\btech\b", _KR_TECH),
    ("금리·물가", r"\bfed\b|\brates?\b|\byields?\b|treasur|inflation|hawkish", r"금리|긴축|연준|Fed|빅스텝|국채|물가|인플레|CPI|PCE|PPI"),
    ("유가·중동", r"\boil\b|crude|\biran\b|hormuz|mideast|middle east", r"유가|이란|중동|호르무즈|종전"),
    ("고용", r"\bjobs?\b|payrolls?|unemployment|hiring", r"고용|실업|일자리"),
    ("산타랠리", r"\bsanta\b", r"산타"),
    ("기업 실적", r"\bearnings\b", r"실적"),
    ("신용·은행", r"\bcredit\b|\bbanks?\b|\bdebt\b", r"신용|은행|부채|자금\s?조달"),
)
US_UP = r"\b(?:ris|rall|climb|gain|advanc|jump|surg|soar|higher|rebound|extend)\w*"
US_DOWN = r"\b(?:fall|fell|drop|slip|slid|sink|sank|tumbl|lower|declin|plung|retreat|slump|sell-?off)\w*"


def us_wrap_side(title: str) -> int | None:
    """미국 증시 마감 기사 제목이면 방향(1 오름 · -1 내림 · 0 섞임), 아니면 None."""
    if not re.search(r"\bstocks?\b|S&P|\bDow\b|\bNasdaq\b|\bWall Street\b", title, re.I) or re.search(
            r"\b(?:asia\w*|europe\w*|japan\w*|nikkei|ftse|chinese|hong kong|india\w*|korea\w*|futures|opinion|week ahead)\b|^(?:why|how|what|is|are|can|should)\b|"
            r"\b(?:china|bank|energy|oil|defense|cruise|airline|retail|crypto|gold|mining|drug|biotech|solar|auto|small-cap|dividend) stocks?\b", title, re.I):
        return None
    if re.search(r"\bmixed\b", title, re.I):
        return 0
    up, down = re.search(US_UP, title, re.I), re.search(US_DOWN, title, re.I)
    if up or down:
        return bool(up) - bool(down)
    return 0 if re.search(r"\b(?:swing|edge|clos|end|choppy|steady)\w*", title, re.I) else None


def is_chip_clue(title: str) -> bool:
    """미국 반도체 소식인지. 반도체만 따로 움직였는데 마감 기사에 이유가 없을 때 단서로 보여 준다."""
    t = _clean_title(title)
    return bool(re.search(r"반도체|엔비디아", t) and re.search(r"트럼프|美|미국|미·?중|수출\s?(?:통제|규제)|엔비디아", t) and not re.search(NEWS_OTHER, t))


def digest_news(items: list[dict], spx: float, sox: float | None = None, start: float = 0.0) -> dict:
    """그날 기사들에서 지수의 이유(최대 2개), 반도체의 이유, 보여 줄 기사를 고른다. 마감 기사가 없으면 빈 값."""
    wraps, chips, us = [], [], []
    for it in items:
        if it["ts"] < start - 600:
            continue
        if it["src"] == "WSJ":
            if (us_wrap_side(it["title"]) or 0) * spx > -0.3 and us_wrap_side(it["title"]) is not None:
                us.append(it)
            continue
        kind = news_kind(it["title"])
        if kind == "wrap" and news_side(it["title"]) * spx > -0.3:
            rs = news_reasons(it["title"])
            wraps.append((it, [r for r in rs if not (r["chip"] and r["side"])], [r for r in rs if r["chip"] and r["side"]]))
        elif kind == "chip":
            chips.append((it, [r for r in news_reasons(it["title"]) if r["chip"] and r["side"]]))
    us = sorted(us, key=lambda i: -i["ts"])[:2]
    if not wraps:
        return {"why": [], "chip": None, "mixed": False, "used": [], "clue": None, **_compare_us(us, "")} if us else {}
    wraps.sort(key=lambda w: (-min(len(w[1]), 2), -min(len(w[2]), 1), "[속보]" in w[0]["title"], w[0]["ts"]))
    main, why, chip_in = wraps[0]
    used, chip, chip_src = [main], None, None
    for it, _, cs in wraps:
        if cs and not chip:
            chip, chip_src = cs[0], it
    for it, cs in chips:
        if cs and (not chip or not why):
            chip, chip_src = cs[0], it
    if not why and chip_in:
        why, chip = [chip_in[0]], None
    if len(why) == 1 and why[0]["conn"] == "에":
        for it, more, _ in wraps[1:]:
            extra = [r for r in more if r["conn"] == "에" and not _same_topic(r["why"], why[0]["why"])]
            if extra:
                why = why + extra[:1]
                used.append(it)
                break
    if chip and any(_same_topic(chip["why"], r["why"]) for r in why):
        chip = None
    if chip and chip_src not in used:
        used.append(chip_src)
    clue = None
    if not chip and _chips_apart(spx, sox):
        clue = max((i for i in items if is_chip_clue(i["title"]) and i not in used), key=lambda i: i["ts"], default=None)
    return {"why": why[:2], "chip": chip, "mixed": "혼조" in main["title"], "used": used, "clue": clue,
            **_compare_us(us, " ".join(i["title"] for i in used))}


def _compare_us(us: list[dict], kr_titles: str) -> dict:
    """WSJ 제목의 주제를 한국 기사 제목과 겹치는 것(same)과 WSJ에만 있는 것(more)으로 나눈다."""
    seen, shown = set(), []
    for i in us:
        new = {name for name, en, _ in NEWS_THEMES if re.search(en, i["title"], re.I)} - seen
        seen |= new
        shown += [i] if new else []  # 새 주제를 말한 기사만 보여 준다
    same = [name for name, _, kr in NEWS_THEMES if name in seen and re.search(kr, kr_titles)]
    return {"us": shown or us[:1], "us_same": same, "us_more": [name for name, _, _ in NEWS_THEMES if name in seen and name not in same]}


def _chips_apart(spx: float, sox: float | None) -> bool:
    return sox is not None and abs(spx) >= 0.2 and abs(sox) >= 0.3 and spx * sox < 0


# ==================== 이유와 그날 숫자를 맞춰 보기 ====================
def _with_and(a: str, b: str) -> str:
    """받침에 맞춰 '과/와'로 잇는다. 한글로 끝나지 않으면 쉼표."""
    c = ord(a[-1]) - 0xAC00
    return f"{a}{'과' if c % 28 else '와'} {b}" if 0 <= c < 11172 else f"{a}, {b}"


def _listed(names: list[str]) -> str:
    """'무역, 산타랠리를'처럼 받침에 맞는 을/를까지 붙인다."""
    c = ord(names[-1][-1]) - 0xAC00
    return ", ".join(names) + ("을" if 0 <= c < 11172 and c % 28 else "를")


def _us_line(news: dict) -> str:
    same, more = news.get("us_same") or [], news.get("us_more") or []
    if same:
        return f"미국 WSJ도 제목에서 {_listed(same)} 들었" + (f"고, {_listed(more)} 함께 적었습니다." if more else "습니다.")
    return f"다만 미국 WSJ는 제목에서 {_listed(more)} 들어, 한국 기사와 이유가 다릅니다." if more else ""


NEWS_TOPICS = (
    ("chip", r"반도체|(?<!오픈)AI|엔비디아|마이크론|오픈AI|브로드컴|오라클|코어위브|젠슨|수출\s?통제|수출\s?규제"),
    ("tech", r"기술[주株·]|빅테크|나스닥"),
    ("rate", r"금리|긴축|연준|Fed|FOMC|매파|비둘기|빅스텝|국채|물가|인플레|CPI|PCE|PPI"),
    ("oil", r"유가|원유|이란|중동|호르무즈"),
    ("trade", r"무역|관세|휴전|희토류|미·?중"),
)


def news_comment(news: dict, spx: float, sox: float | None, qqq: float | None, y_prev: float | None, y_now: float | None, oil: float | None) -> str:
    """뉴스가 꼽은 이유 + 같은 날 숫자가 그 이유와 맞는지. 이유가 없으면 빈 글."""
    why, chip = news.get("why") or [], news.get("chip")
    if not why:
        if not (news.get("us_same") or news.get("us_more")):
            return ""
        moved = [f"{name} {abs(v):.2f}% {'올랐' if v > 0 else '내렸'}" for name, v in (("S&P 500은", spx), ("반도체(SOX)는", sox)) if v is not None]
        lack = "한국 마감 기사 제목에는 이유가 없고," if news["used"] else "한국 마감 기사는 찾지 못했고,"
        return f"{lack} 미국 WSJ는 제목에서 {_listed(news['us_same'] + news['us_more'])} 들었습니다. {'고, '.join(moved)}습니다."
    # 제목이 말한 방향(없으면 이유의 좋고 나쁨)이 S&P 500과 반대면 '때문에'가 아니라 '속에도'로 적는다
    against = [abs(spx) >= 0.15 and not news["mixed"] and (r["side"] or _tone(r["why"])) * spx < 0 for r in why]
    names = [r["why"] for r, no in zip(why, against) if r["conn"] == why[0]["conn"] and no == against[0]]
    cause = _with_and(*names) if len(names) == 2 else names[0]
    if news["mixed"] or abs(spx) < 0.15:
        link = {"에": " 속에", "속": " 속에", "에도": "에도", "앞두고": " 앞두고"}[why[0]["conn"]]
        out = [f"{cause}{link} " + (f"지수가 엇갈렸습니다(S&P 500 {spx:+.2f}%)." if news["mixed"] else f"S&P 500은 거의 제자리였습니다({spx:+.2f}%).")]
    else:
        link = {"에": " 속에도" if against[0] else "에", "속": " 속에", "에도": "에도", "앞두고": " 앞두고"}[why[0]["conn"]]
        out = [f"{cause}{link} S&P 500이 {abs(spx):.2f}% {'올랐' if spx > 0 else '내렸'}습니다."]
    # '금리 인상에도 올랐다'처럼 오르내린 이유가 아닌 문장에는 '이유'라고 붙이지 않는다
    out[0] = ("언론 보도: " if against[0] or why[0]["conn"] in ("에도", "속") else "언론이 꼽은 이유: ") + out[0]
    if _us_line(news):
        out.append(_us_line(news))
    text, up = "·".join(names), spx > 0
    good, bad, soft, more = [], [], [], []
    sox_done = tech_done = False
    if chip and sox is not None and abs(sox) >= 0.2 and chip["side"] * sox > 0:
        how = "거꾸로 " if spx * sox < 0 else "더 크게 " if abs(sox) >= abs(spx) + 0.5 else ""
        out.append(f"반도체(SOX {sox:+.2f}%)는 {chip['why']}에 {how}{'올랐' if sox > 0 else '내렸'}습니다.")
        sox_done = True
    elif _chips_apart(spx, sox):
        out.append(f"다만 반도체(SOX {sox:+.2f}%)는 거꾸로 {'올랐' if sox > 0 else '내렸'}는데, 마감 기사 제목에는 그 이유가 없습니다.")
        sox_done = True
    found = sorted((m.start(), key) for key, rx in NEWS_TOPICS for m in [re.search(rx, text)] if m) if why[0]["conn"] in ("에", "속") and not against[0] else []
    for at, key in found:
        part = re.split(r"[·,]", text[at:])[0]
        if key in ("chip", "tech", "trade"):
            # 기술주 얘기는 나스닥(QQQ)으로, 반도체·무역 얘기는 반도체(SOX)로 맞춰 본다. AI는 둘 중 하나만 맞아도 맞는 것으로 본다.
            if tech_done if key == "tech" else sox_done:
                continue
            semi, tech = ("반도체(SOX", sox, "가"), ("나스닥(QQQ", qqq, "이")
            ai = key == "chip" and re.search(r"(?<!오픈)AI", text)
            seen = [x for x in ([tech] if key == "tech" else [semi, tech] if ai else [semi]) if x[1] is not None]
            sox_done, tech_done = sox_done or key != "tech", tech_done or key == "tech" or bool(ai)
            if news["mixed"] or abs(spx) < 0.3:
                hit = next((x for x in seen if abs(x[1]) >= 0.5 and x[1] * _tone(part) > 0), None)
                if hit:
                    good.append(f"{hit[0]} {hit[1]:+.2f}%){hit[2]} {'크게 ' if abs(hit[1]) >= 2 else ''}{'올랐' if hit[1] > 0 else '빠졌'}")
                continue
            hit = next((x for x in seen if x[1] * spx > 0 and abs(x[1]) > abs(spx)), None)
            if hit:
                more.append(hit)
            elif seen and key != "trade" and all(x[1] * (1 if up else -1) < abs(spx) - 0.2 for x in seen):
                what = "기술주" if key == "tech" else "AI" if ai else "반도체"
                x = seen[0]
                did = "거의 그대로라" if abs(x[1]) < 0.15 else f"S&P 500보다 덜 {'올라' if up else '빠져'}" if x[1] * spx > 0 else f"거꾸로 {'내려' if up else '올라'}"
                bad.append(f"{x[0]} {x[1]:+.2f}%){'는' if x[2] == '가' else '은'} {did}, {what} 때문만으로 보기는 어렵습니다")
        elif key == "rate" and y_prev and y_now:
            bp = (y_now - y_prev) * 100
            want = -_tone(part) or (-1 if up else 1)
            if abs(bp) < 3.0:
                soft.append(f"10년 금리({y_now:.2f}%)는 거의 그대로라, 금리 쪽 이유는 숫자로 뚜렷하지 않습니다")
            elif bp * want > 0:
                good.append(f"10년 금리가 {y_prev:.2f}%에서 {y_now:.2f}%로 {'올랐' if bp > 0 else '내렸'}")
            else:
                bad.append(f"10년 금리는 오히려 {y_prev:.2f}%에서 {y_now:.2f}%로 {'올라' if bp > 0 else '내려'}, 금리만으로 설명되지는 않습니다")
        elif key == "oil" and oil is not None and abs(oil) >= 1:
            if oil * (-_tone(part) or (-1 if up else 1)) > 0:
                good.append(f"유가(브렌트)가 {abs(oil):.1f}% {'올랐' if oil > 0 else '내렸'}")
    if more:
        who = "와 ".join(f"{x[0]} {x[1]:+.2f}%)" for x in sorted(more, key=lambda x: x[2] == "이")[:2])
        good.insert(0, f"{who}{'이' if len(more) > 1 else more[0][2]} S&P 500보다 더 {'올랐' if up else '빠졌'}")
    if good:
        out.append(f"숫자로도 {'고, '.join(good)}습니다.")
    if bad or soft:
        out.append(f"{'또' if any(x.startswith('다만') for x in out) else '다만'} {(bad + soft)[0]}.")
    return " ".join(out)


def news_links(news: dict) -> list[dict]:
    """코멘트에 쓴 기사들 (단서 기사는 맨 뒤에)."""
    clue = [{**news["clue"], "tag": "반도체 단서: "}] if news.get("clue") else []
    return [{**i, "tag": ""} for i in news.get("used", []) + news.get("us", [])] + clue


NEWS_WHY_NOT = {
    "open": "장이 끝나기 전이라 마감 기사가 아직 없어",
    "ok": "마감 기사 제목에 이유가 나오지 않아",
    "wait": "마감 기사를 아직 찾지 못해",
    "late": "마감 기사가 언론사 목록에서 이미 사라져",
    "down": "언론사 기사 목록에 연결되지 않아",
}


# ==================== 종합 분석: 뉴스 + 시장 숫자 + 신용 스프레드를 한 결론으로 ====================
# S&P 500이 200일선에서 얼마나 떨어져 있나 × 하이일드(HY) 스프레드가 한 달 새 벌어졌나
#   → 그 뒤 석 달(63거래일) 안에 S&P 500이 10% 넘게 빠진 적이 100번 중 몇 번인가 (2007-11–2026-09, 4,737거래일)
# FRED는 최근 3년만 공개해서 신용은 채권 ETF(HYG÷IEI)의 4주 움직임으로 대신 셌다. 최근 3년은 실제 값과 93% 일치했다.
DROP_ODDS = {"위": {False: 9, True: 14, None: 10}, "중간": {False: 22, True: 49, None: 35}, "아래": {False: 39, True: 39, None: 39}}
DROP_USUAL = 18                     # 조건 없이 모든 날
LINE_BAND = 2.0                     # 200일선 위아래 2% 안이면 갈림길
HY_WIDER = 15.0                     # HY가 한 달 새 15bp 넘게 벌어지면 '나빠지는 중' (신용 진단의 '확대'와 같은 기준)
BIG_FALL, BIG_FALL_ODDS = -1.5, 18  # 초록불 조건이어도 하루에 1.5% 넘게 빠진 날은 9번이 아니라 18번
CREDIT_OLD_DAYS = 10                # 신용 값이 이보다 오래되면 쓰지 않는다
CREDIT_NEWS = r"신용(?!\s?카드)|부실|부도|파산|디폴트|회사채|사모\s?대출|자금\s?(?:난|경색)"


def _credit_line(credits: list[dict], price_day: str) -> tuple[str, dict | None]:
    """신용 스프레드 세 가지를 두 문장으로. 뒤의 값은 판정에 쓸 HY (없거나 오래됐으면 None)."""
    got = {c["key"]: c for c in credits if c.get("ok")}
    hy, mid, low = got.get("HY_OAS"), got.get("B_OAS"), got.get("CCC_OAS")
    if not hy:
        return "값을 받지 못해 빼고 봤습니다.", None
    day = f"{int(hy['last_date'][5:7])}/{int(hy['last_date'][8:10])}"
    if (date.fromisoformat(price_day) - date.fromisoformat(hy["last_date"])).days > CREDIT_OLD_DAYS:
        return f"값이 {day}에서 멈춰 있어 빼고 봤습니다.", None
    move, line = hy["chg_1m"], {1: "경계선", 2: "위험선"}
    text = f"HY 스프레드({hy['val_str']})는 한 달 새 "
    text += f"거의 그대로입니다({move:+.0f}bp)." if abs(move) < HY_WIDER else f"{abs(move):.0f}bp {'벌어졌' if move > 0 else '줄었'}습니다."
    if mid and low:
        weak, middle = f"가장 약한 회사(CCC {low['val_str']}, 한 달 {low['chg_1m']:+.0f}bp)", f"중간 등급(Single-B {mid['val_str']})"
        if mid["level"]:
            text += f" {middle}까지 {line[mid['level']]} 위라, 약한 회사만의 문제가 아닙니다."
        elif low["level"]:
            who = f"HY와 {weak} 모두" if hy["level"] == low["level"] else f"{weak}는"
            text += f" {who} {line[low['level']]} 위지만, {middle}까지 번지지는 않았습니다."
        elif hy["level"]:
            text += f" 수준은 {line[hy['level']]} 위입니다."
        else:
            text += f" {weak}까지 모두 안정 구간입니다."
    return f"{text} ({day} 기준)", hy


def combine_view(spx: dict, q_alarm: tuple, credits: list[dict], news: dict) -> dict:
    """뉴스·시장·신용을 한 결론으로 묶는다. 색은 과거 기록(DROP_ODDS)으로만 정하고, 뉴스는 왜 움직였는지 설명하는 데 쓴다."""
    chg, line = spx["chg_pct"], spx["sma200"]
    credit, hy = _credit_line(credits, spx["last_date"])
    move = hy["chg_1m"] if hy else None
    wider = None if move is None else move >= HY_WIDER
    state = "" if move is None else "나빠지는 중" if wider else "나아지는 중" if move <= -HY_WIDER else "그대로"

    # ① 뉴스·주가·신용이 서로 맞는지
    why = news.get("why") or []
    tone = 0 if not why or news.get("mixed") or why[0]["conn"] in ("속", "앞두고") else _tone(why[0]["why"]) or why[0]["side"]
    names = {"HY_OAS": "HY", "B_OAS": "Single-B", "CCC_OAS": "CCC"}
    over = [(names[s["key"]], s["danger"]) for s in FRED_CREDIT_SPECS for c in credits if hy and c.get("ok") and c["key"] == s["key"] and c["level"] == 2]
    high = "위험선" if over else "경계선" if hy and any(c.get("ok") and c["key"] in names and c["level"] == 1 for c in credits) else ""
    calm = f"수준은 아직 {high} 위입니다." if high else "기업 부도 걱정으로 번진 흔적은 없습니다."
    if abs(chg) < 0.15:
        lead = "주가는 거의 제자리였"
        fit = {"": "습니다.", "나아지는 중": f"고 신용은 나아지는 중이지만, {calm}" if high else "고 신용은 나아지는 중입니다.",
               "그대로": f"고 신용도 그대로입니다. {calm}" if high else "고 신용도 그대로입니다.",
               "나빠지는 중": "지만 신용은 나빠지는 중입니다. 채권 쪽이 먼저 조심하고 있습니다."}[state]
    else:
        lead = f"주가가 {'올랐' if chg > 0 else '내렸'}"
        if tone:
            lead = f"{'좋은' if tone > 0 else '나쁜'} 소식에{'' if tone * chg > 0 else '도'} {lead}"
        if chg > 0:
            fit = {"": "습니다.",
                   "나아지는 중": f"고 신용도 나아지는 중이지만, {calm}" if high else "고 신용도 나아지는 중이라, " + ("시장이 악재를 버텨 내고 있습니다." if tone < 0 else "좋은 신호가 겹쳤습니다."),
                   "그대로": f"고 신용은 그대로입니다. {calm}" if high else "고 신용은 그대로입니다. " + ("악재가 신용까지 번지지는 않았습니다." if tone < 0 else "서로 어긋나는 곳은 없습니다."),
                   "나빠지는 중": "지만 신용은 나빠지는 중입니다. 채권 쪽은 아직 안심하지 않고 있습니다."}[state]
        else:
            fit = {"": "습니다.",
                   "나아지는 중": f"지만 신용은 나아지는 중입니다. {calm}",
                   "그대로": f"지만 신용은 그대로입니다. {calm}",
                   "나빠지는 중": "고 신용도 나빠지는 중이라, " + ("호재도 힘을 쓰지 못하고 있습니다." if tone > 0 else "나쁜 신호가 겹쳤습니다.")}[state]
    body = [lead + fit]
    if hy and not wider and chg <= -1.0 and hy["last_date"] < spx["last_date"]:
        body.append("신용 값은 하루 이틀 늦게 나와, 이날 충격은 아직 안 들어 있습니다.")
    if hy and tone < 0 and re.search(CREDIT_NEWS, why[0]["why"]):
        credit += " 언론이 말한 신용 걱정은 이 숫자에" + ("도 보입니다." if wider else " 아직 보이지 않습니다.")
    if not line:
        return {"light": "⚪", "head": "⚪ 200일선을 계산하지 못해 색을 정하지 않음", "body": " ".join(body), "credit": credit, "flip": ""}

    # ② 200일선과의 거리 × 신용 방향 → 과거 기록 → 색
    gap = (spx["val"] / line - 1) * 100
    where = "위" if gap >= LINE_BAND else "아래" if gap <= -LINE_BAND else "중간"
    odds = DROP_ODDS[where][wider]
    light = "⚪" if where == "중간" and wider is None else "🟢" if odds <= 10 else "🟡" if odds <= 30 else "🔴"
    spot = {"위": f"200일선보다 {gap:.1f}% 위에 있습니다.", "중간": f"200일선에 걸쳐 있습니다({gap:+.1f}%).", "아래": f"200일선보다 {-gap:.1f}% 아래에 있습니다."}[where]
    link = "그래도 " if light == "🟢" and (chg <= -0.15 or wider) else "다만 " if light != "🟢" and chg > -0.15 and not wider and not high else ""
    usual = f"평소 {DROP_USUAL}번" + (f", 신용이 안 나빠졌으면 {DROP_ODDS[where][False]}번" if wider and where != "아래" else "")
    body.append(f"{link}S&P 500은 {spot} {'주가와 신용이' if hy else '주가가'} 이랬던 날 뒤, 석 달 안에 10% 넘게 빠진 적은 과거 100번 중 {odds}번입니다({usual}).")

    # ③ 초록불이어도 당장 조심할 일이 있으면 한 단계 낮춘다
    alarms = [("하루 낙폭이 큼", f"하루에 1.5% 넘게 빠진 날은 {BIG_FALL_ODDS}번으로 늘어", "낙폭이 잦아듦")] if chg <= BIG_FALL else []
    alarms += [q_alarm] if q_alarm else []
    alarms += [("신용 수준은 위험선 위", f"{n} 스프레드가 위험선({t:,.0f}bp) 위라", f"{n} {t:,.0f}bp 아래로 내려옴") for n, t in over]
    alarm = alarms[0] if light == "🟢" and alarms else ()
    if alarm:
        light = "🟡"
        body.append(f"다만 {alarm[1]} 한 단계 낮춰 봅니다.")
    body.append({"🟢": "한꺼번에 따라 사기보다 계획대로 나눠 사는 쪽이 부담이 적은 구간입니다.",
                 "🟡": "새로 산다면 금액을 줄여 나누는 편이 낫습니다.",
                 "🔴": "팔라는 뜻은 아니지만 크게 흔들리기 쉬운 때라, 한꺼번에 사지 말고 현금을 남겨 두는 편이 낫습니다.",
                 "⚪": f"신용이 나빠지지 않았으면 {DROP_ODDS[where][False]}번, 나빠지는 중이면 {DROP_ODDS[where][True]}번이라, 신용 값을 받아야 색을 정할 수 있습니다."}[light])

    flow = {"위": "오르는 흐름", "중간": "200일선 갈림길", "아래": "내리는 흐름"}[where]
    also = "도" if (where, state) in (("위", "나아지는 중"), ("아래", "나빠지는 중")) else "은"
    head = f"{light} {flow}, " + (alarm[0] if alarm else f"신용{also} {state}" + (f"({'아직 ' if state == '나아지는 중' else ''}{high} 위)" if high else "") if state else "신용 값은 빠짐")

    # ④ 색이 바뀌는 조건
    name = "S&P 500" if spx.get("symbol", "^GSPC") == "^GSPC" else spx["symbol"]
    high, low, now = f"{name} {line * (1 + LINE_BAND / 100):,.0f}(200일선 +2%)", f"{line * (1 - LINE_BAND / 100):,.0f}(200일선 -2%)", f"지금 {move:+.0f}bp" if hy else ""
    worse, better = f"HY 한 달 변화 +15bp 이상({now})", f"HY 한 달 변화 +15bp 미만({now})"
    flip = {
        ("위", False): f"🟡 {high} 아래로 내려오거나 {worse}",
        ("위", True): f"🟢 {better} · 🔴 {high} 아래로 내려옴",
        ("위", None): f"⚪ {high} 아래로 내려옴",
        ("중간", False): f"🟢 {high} 위로 올라섬 · 🔴 {low} 아래로 내려가거나 {worse}",
        ("중간", True): f"🟡 {better} 또는 {high} 위로 올라섬",
        ("중간", None): "신용 값이 들어오면 정해짐",
        ("아래", False): f"🟡 {name} {low} 위로 올라섬",
        ("아래", True): f"🟡 {name} {low} 위로 올라서고 {better}",
        ("아래", None): f"{name} {low} 위로 올라섬",
    }[(where, wider)]
    if alarm:
        flip = f"🟢 {' + '.join(a[2] for a in alarms)}"
    return {"light": light, "head": head, "body": " ".join(body), "credit": credit, "flip": flip}


# ==================== 그날 장 자동 분석 요약 엔진 ====================
def qqq_alarm(spot: float, short_r: dict, alert_line: float | None) -> tuple:
    """QQQ가 하락 주의선 아래일 때 (제목말, 이유, 풀리는 조건). 괜찮으면 빈 값. 바닥이 깨진 것은 같은 크기로 빠진 다른 날과 차이가 없어 쓰지 않는다."""
    if alert_line is not None and spot < alert_line:
        return "QQQ는 주의선 아래", f"QQQ가 하락 주의선(${alert_line:,.1f}) 아래라", "QQQ 주의선 회복"
    return ()


def generate_daily_analysis(
    indices: list[dict],
    macros: list[dict],
    credit_diag: dict,
    sectors: list[dict],
    core_data: dict,
    watch_tickers: list[str],
    price_map: dict,
    cal_rows: list[dict],
    day_news: dict | None = None,
    credits: list[dict] | None = None,
) -> dict:
    idx_map = {x["key"]: x for x in indices if x.get("ok")}
    mac_map = {m["key"]: m for m in macros if m.get("ok")}

    ev_by_date: dict[str, list[str]] = {}
    for c in cal_rows:
        if c["diff"] >= 0 and (c["date"] in ev_by_date or len(ev_by_date) < 3):
            ev_by_date.setdefault(c["date"], []).append(c["title"].split("·")[0].strip())
    next_ev_str = " · ".join([f"{d[5:]} {' / '.join(t)}" for d, t in ev_by_date.items()]) or "등록된 임박 일정 없음"

    missing = [spec["label"] for spec in INDEX_SPECS if spec["key"] not in idx_map]
    missing += [spec["label"] for spec in MACRO_SPECS if spec["key"] not in mac_map]
    if len(sectors) < len(SECTOR_ETFS):
        missing.append(f"섹터 {len(SECTOR_ETFS) - len(sectors)}개")
    missing += [sym for sym in watch_tickers if sym not in core_data or not core_data[sym][3].get("price_live", True)]
    if "SPX" not in idx_map or "QQQ" not in core_data or not core_data["QQQ"][3].get("price_live", True):
        return {"ok": False, "missing": missing, "next_events": next_ev_str}

    spx = idx_map["SPX"]
    sox = idx_map.get("SOX")
    us10y = mac_map.get("US10Y")
    vix = mac_map.get("VIX")
    brent = mac_map.get("BRENT")

    q_spot, q_chg, _, q_s, q_l = core_data["QQQ"]
    q_al = q_s["alert_line"] or q_l["alert_line"]
    q_below_alert = q_al is not None and q_spot < q_al
    q_p = price_map.get("QQQ")
    q_sma200 = q_p["sma200"] if q_p and "sma200" in q_p else None

    up_sec = [s for s in sectors if s["chg_pct"] > 0]
    dn_sec = [s for s in sectors if s["chg_pct"] < 0]
    lead_sec = ", ".join([f"{s['name']}({s['chg_pct']:+.1f}%)" for s in sectors[:3]]) if sectors else "확인 못함"
    lag_sec = ", ".join([f"{s['name']}({s['chg_pct']:+.1f}%)" for s in sectors[-2:]]) if len(sectors) >= 2 else "확인 못함"

    spx_chg = spx["chg_pct"]
    sox_chg = sox["chg_pct"] if sox else 0.0
    spx_spot = ""
    if spx["sma50"] and spx["sma200"]:
        above = (spx["val"] >= spx["sma50"], spx["val"] >= spx["sma200"])
        was = (not spx["prev_sma50"] or spx["prev"] >= spx["prev_sma50"], not spx["prev_sma200"] or spx["prev"] >= spx["prev_sma200"])
        spx_spot = "동시에 되찾았" if all(above) and not any(was) else "위에 있" if all(above) else "사이에 있" if any(above) else "아래에 있"

    divergences = []
    semi_div = False
    if sox:
        if spx_chg > 0.2 and sox_chg < -0.2:
            semi_div = True
            divergences.append(f"지수는 상승(S&P {spx_chg:+.2f}%)했으나 반도체(SOX {sox_chg:+.2f}%)만 하락하는 엇박자 발생")
        elif spx_chg - sox_chg >= 1.2:
            semi_div = True
            divergences.append(f"지수 대비 반도체(SOX {sox_chg:+.2f}%)의 상대 약세 뚜렷")
        elif sox_chg - spx_chg >= 1.5 and sox_chg > 0:
            divergences.append(f"반도체(SOX {sox_chg:+.2f}%)가 지수 상승을 강하게 선도")

    rate_vix_div = False
    if vix and us10y and vix["val"] < 18.0 and us10y["val"] >= 4.90:
        rate_vix_div = True
        streak_txt = f" ({us10y['over5_streak']}거래일 연속 5%↑)" if us10y.get("over5_streak", 0) >= 2 else ""
        divergences.append(f"공포지수(VIX {vix['val']:.1f})는 차분하지만 미국 10년 금리가 {us10y['val']:.2f}%{streak_txt}로 높아 부담 지속")

    if credit_diag.get("ok") and credit_diag["level"] >= 1:
        divergences.append(f"신용 시장: {credit_diag['regime']} — {credit_diag['trend_txt'].replace('**', '')}")

    n_sec = len(sectors)
    q_risk, q_alarm = "", qqq_alarm(q_spot, q_s, q_al)
    if q_below_alert:
        q_risk = f"QQQ는 하락 주의선(${q_al:,.1f}) 아래라 하루 움직임이 커지기 쉽습니다."

    # ---- 뉴스 한 줄 · 시장 한 줄 · 신용까지 묶은 결론 ----
    news = digest_news(day_news["items"], spx_chg, sox_chg if sox else None, day_news["start"]) if day_news else {}
    y_now = us10y["val"] if us10y else None
    y_prev = y_now / (1 + us10y["chg_pct"] / 100) if us10y else None
    news_part = news_comment(news, spx_chg, sox_chg if sox else None, q_chg, y_prev, y_now, brent["chg_pct"] if brent else None)
    many = max(len(up_sec), len(dn_sec))
    sec_scope = f"{'' if n_sec == len(SECTOR_ETFS) else '조회된 '}{n_sec}개 섹터"
    moved = "" if news_part else f"S&P 500이 {abs(spx_chg):.2f}% {'올랐' if spx_chg >= 0 else '내렸'}습니다."
    bits = []
    if n_sec:
        bits.append((f"{sec_scope}가 모두 " if many == n_sec else f"{sec_scope} 중 {many}개가 ") + ("올랐" if len(up_sec) >= len(dn_sec) else "내렸"))
    if spx_spot:
        bits.append(f"S&P 500은 50일선·200일선{'을' if '되찾' in spx_spot else ''} {spx_spot}")
    load = ["QQQ 200일선 아래"] if q_sma200 and q_spot < q_sma200 and spx["sma200"] and spx["val"] >= spx["sma200"] else []
    load += [f"미국 10년 금리 {us10y['val']:.2f}%"] if us10y and us10y["val"] >= 4.9 else []
    load += [f"브렌트유 ${brent['val']:.0f}"] if brent and brent["val"] >= 85 else []
    load += [f"공포지수 {vix['val']:.0f}"] if vix and vix["val"] >= 20 else []
    load += [f"반도체 약세(SOX {sox_chg:+.2f}%)"] if semi_div and "SOX" not in news_part else []
    market = "고, ".join(bits) + "습니다." if bits else ""
    market = " ".join(x for x in (moved, market, f"부담은 {', '.join(load)}입니다." if load else "", q_risk) if x)
    view = combine_view(spx, q_alarm, credits or [], news)

    q_until = f"{int(q_s['expiry'][5:7])}/{int(q_s['expiry'][8:10])}까지" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", q_s["expiry"]) else "1–2주 안"
    base_case = f"옵션이 보는 QQQ 범위는 {q_until} ${q_s['em_low']:,.0f}–${q_s['em_high']:,.0f}입니다. 과거에는 4번 중 3번꼴로 이 안에서 끝났습니다."
    base_case += " 반도체 약세가 이어지는지도 함께 보세요." if semi_div else ""

    risk_triggers = []
    if us10y and us10y["val"] >= 4.9:
        risk_triggers.append(f"10년 금리({us10y['val']:.2f}%) 추가 상승")
    if semi_div:
        risk_triggers.append("반도체 2차 하락 확산")
    if brent and brent["val"] >= 85:
        risk_triggers.append(f"브렌트유(${brent['val']:.1f}) 재급등")
    if credit_diag.get("ok") and credit_diag["level"] >= 1:
        risk_triggers.append("신용 스프레드(HY·Single-B) 추가 확대")
    if not risk_triggers:
        risk_triggers.append("예상 밖 물가·정책 악재 출회")
    bear_tail = "QQQ 하락 폭이 더 커질 수 있습니다." if q_risk else (f"QQQ가 하락 주의선(${q_al:,.1f}) 아래로 내려가면 하루 움직임이 커질 수 있습니다." if q_al is not None else "QQQ의 하루 움직임이 커질 수 있습니다.")
    bear_case = f"{' 또는 '.join(risk_triggers)} 시 {bear_tail}"

    flip_conds = []
    if q_sma200:
        flip_conds.append(f"QQQ 200일선(${q_sma200:,.1f}) {'회복' if q_spot < q_sma200 else '이탈'}")
    if us10y:
        flip_conds.append("미 10년 금리 5.0% 아래 이틀 연속 마감" if us10y["val"] >= 4.95 else "미 10년 금리 5.0% 재돌파 여부")
    if q_al is not None:
        flip_conds.append(f"QQQ 주의선(${q_al:,.1f}) {'회복' if q_below_alert else '방어'} 여부")

    above_all, between_ma, below_all, short_only = [], [], [], []
    for sym in watch_tickers:
        if sym == "QQQ":
            continue
        _, code = trend_position(price_map.get(sym))
        if code == "above_all":
            above_all.append(sym)
        elif code == "between":
            between_ma.append(sym)
        elif code == "below_all":
            below_all.append(sym)
        elif code.startswith("short_only"):
            short_only.append(sym)

    return {
        "ok": True,
        "missing": missing,
        "n_sec": n_sec,
        "can_judge_div": bool(sox and vix and us10y),
        "view": view,
        "news": news,
        "news_part": news_part,
        "market": market,
        "base_case": base_case,
        "bear_case": bear_case,
        "flip_conds": " · ".join(flip_conds),
        "next_events": next_ev_str,
        "up_cnt": len(up_sec),
        "dn_cnt": len(dn_sec),
        "lead_sec": lead_sec,
        "lag_sec": lag_sec,
        "divergences": divergences,
        "above_all": above_all,
        "between_ma": between_ma,
        "below_all": below_all,
        "short_only": short_only,
        "spx_trend": trend_position(price_map.get("^GSPC") or price_map.get("SPY"))[0],
        "qqq_trend": trend_position(price_map.get("QQQ"))[0],
        "rut_trend": trend_position(price_map.get("^RUT") or price_map.get("IWM"))[0],
    }


def make_plain_comment(symbol: str, spot: float, short_r: dict, long_r: dict) -> str:
    """지금 자리 → 위험 → 가까운 옵션 가격 순서로, 과거 기록에서 확인된 말만 한다."""
    if not short_r.get("price_live", True):
        return (
            f"야후에서 **{symbol}** 현재가를 받지 못해 요약을 만들지 않았습니다. "
            f"화면의 가격은 {short_r.get('price_note', '저장값')}이니 판단에 쓰지 마세요."
        )

    thin = "⚠️ **옵션 거래가 얇아 예상 범위와 검토가의 신뢰도가 낮습니다.** " if short_r.get("low_liquidity") and short_r.get("opt_state") != "hv_fallback" else ""
    gap, side = short_r.get("gap200"), trend_side(short_r.get("gap200"))
    if side == "mid":
        parts = [f"200일선에 걸쳐 있습니다({gap:+.1f}%). 오르는 쪽인지 내리는 쪽인지 아직 갈리지 않은 자리입니다."]
    elif side:
        parts = [f"200일선보다 {gap_words(gap)}라 **{'오르는' if side == 'up' else '내리는'} 흐름**입니다."]
    else:
        parts = [f"상장 {short_r.get('bars', 0)}일이라 200일선이 아직 없어, 추세 판단은 보류합니다."]

    risk = month_risk(symbol, short_r, long_r)
    if risk is not None and symbol in INDEX_ETFS:
        parts.append(f"과거 지수가 이 자리였을 때 한 달 안에 10% 넘게 빠진 적은 **100번 중 약 {risk}번**입니다(평소 {RISK_USUAL[True]}번).")
    elif risk is not None:
        seen = "옵션 변동성을 받지 못해 어림한 하루 움직임은" if short_r.get("iv_est") else "옵션이 예상하는 하루 움직임은"
        parts.append(f"{seen} ±{day_move(short_r, long_r):.1f}%입니다. 과거 변동성이 이만했던 개별주는 한 달 안에 10% 넘게 빠진 적이 **100번 중 약 {risk}번**입니다(평소 {RISK_USUAL[False]}번).")
    if short_r.get("opt_state") == "hv_fallback":
        return " ".join(parts + [f"옵션 값을 받지 못해 최근 20일 변동성으로 어림한 범위만 보여 줍니다: 7일 **${short_r['em_low']:,.1f}–${short_r['em_high']:,.1f}**."])
    parts.append(f"옵션이 보는 {until_text(short_r)} 범위는 **{range_text(short_r)}**입니다. 과거에는 10번 중 7번이 이 안에서 끝났습니다.")
    e_day, e_sure = next_earn_day(symbol)
    if e_day and (earn_in_range(symbol, short_r) or earn_in_range(symbol, long_r)):
        which = "단기 범위부터" if earn_in_range(symbol, short_r) else f"{until_text(long_r)} 범위에"
        est = short_r.get("iv_est") or short_r.get("opt_state") == "hv_fallback"
        parts.append(f"다음 실적({earn_kr(symbol, e_day)[0]}{'' if e_sure else ' 예상'})이 {which} 들어 있어, "
                     + ("이 기간에는 실적 반응이 더해질 수 있습니다. 다만 지금 범위는 어림값이라 그 반응이 빠져 있습니다." if est else "그 폭에는 실적 반응까지 포함돼 있습니다."))
    lock_r = short_r if lockup_in_range(symbol, short_r) else long_r if lockup_in_range(symbol, long_r) else None
    if lock_r:
        inside = [d for d in lockup_days(symbol) if d <= range_end(lock_r)]
        parts.append(f"{until_text(lock_r)} 락업 해제가 {len(inside)}번({', '.join(f'{int(d[5:7])}/{int(d[8:10])}' for d in inside)}) 있습니다. 풀린 주식이 한꺼번에 팔리면 평소보다 크게 흔들릴 수 있습니다.")
    return thin + " ".join(parts)


def event_kst(ev: dict) -> tuple[date, str, float | None]:
    """일정의 한국 날짜, 시각 표시, 지나는 때(알 수 없으면 None). 서머타임은 자동으로 반영된다."""
    at = lambda hm: datetime.strptime(f"{ev['date']} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=US_TZ).astimezone(KST)
    try:
        if ev.get("sess"):
            a, b = at("09:30"), at("16:00")
            return a.date(), f"{a:%H:%M} 개장 – 다음 날 {b:%H:%M} 마감", b.timestamp()
        if ev.get("et"):
            t = at(ev["et"])
            return t.date(), f"{t:%H:%M}" + (" 이후 (장 마감 뒤)" if ev.get("after") else ""), None if ev.get("after") else t.timestamp()
    except ValueError:  # 구글 시트에 시각이 잘못 적힌 경우
        pass
    return datetime.strptime(ev["date"], "%Y-%m-%d").date(), "", None


def get_calendar_rows(events: list[dict]):
    """화면용 일정: date를 한국 날짜로 바꾼다. 원본(cal_dated)은 미국 날짜 그대로 둔다."""
    now, rows = datetime.now(KST), []
    for ev in events:
        day, when, end = event_kst(ev)
        diff = (day - now.date()).days
        ago = now.timestamp() - end if end else -1
        if diff >= 0 and ago >= (0 if ev.get("sess") else 3600):
            diff, dday = -1, "✅ 오늘 지남"  # 날짜는 오늘이어도 끝난 일정이다. diff가 음수라 브리핑·일정·AI 질문에서 모두 빠진다
        elif diff >= 0 and ago >= 0:
            dday = "🔥 방금 시작"  # 시작한 지 1시간 안
        elif ev.get("sess") and end and diff < 0 and now.timestamp() < end:
            diff, dday = 0, "🔥 진행 중"  # 한국은 자정이 지났지만 아직 그 거래일의 장중
        else:
            dday = f"D-{diff}" if diff > 0 else ("🔥 오늘" if diff == 0 else f"종료({abs(diff)}일전)")
        rows.append({**ev, "date": day.isoformat(), "when": when, "day_kr": f"{day.month}/{day.day}({'월화수목금토일'[day.weekday()]})", "diff": diff, "dday": dday})
    rows.sort(key=lambda x: (x["date"], x["when"] or "99"))
    return rows


def day_reaction(day: str) -> tuple[float | None, tuple | None]:
    """그날 QQQ 종가 변화율과 10년 금리(전날, 그날). 이미 받아 둔 시세만 쓰고 새로 묻지 않는다."""
    if datetime.now(US_TZ) < datetime.strptime(f"{day} 16:20", "%Y-%m-%d %H:%M").replace(tzinfo=US_TZ):
        return None, None  # 장이 끝나기 전에는 결과가 아니다
    done, pair = datetime.strptime(f"{day} 16:15", "%Y-%m-%d %H:%M").replace(tzinfo=US_TZ).timestamp(), {}
    for sym in ("QQQ", "^TNX"):
        e = _market_store()["px"].get(sym) or {}
        tail = (e.get("row") or {}).get("tail") or {}
        before = [d for d in sorted(tail) if d < day]
        if day in tail and before and e.get("ts", 0) >= done:
            pair[sym] = (tail[before[-1]], tail[day])
    q, y = pair.get("QQQ"), pair.get("^TNX")
    if y and y[1] > 20:
        y = (y[0] / 10, y[1] / 10)
    return ((q[1] / q[0] - 1) * 100 if q else None), y


def reaction_text(r: dict) -> str:
    bits = [f"QQQ {r['qqq']:+.1f}%"] if r.get("qqq") is not None else []
    if r.get("y10"):
        bits.append(f"10년 금리 {r['y10'][0]:.2f}% → {r['y10'][1]:.2f}%")
    return " · ".join(bits)


def macro_results(events: list[dict]) -> list[dict]:
    """지난 주요 지표와 그날 시장 반응 (최신순). 발표값을 아직 넣지 않은 지표는 시장 반응만 보여 준다."""
    known = (load_auto_calendar() or {}).get("results") or MACRO_RESULTS
    out, have = [dict(r) for r in known], {(r["date"], r["kind"]) for r in known}
    for ev in events:
        if ev.get("kind") and (ev["date"], ev["kind"]) not in have:
            q, y = day_reaction(ev["date"])
            if q is not None:
                out.append({**ev, "title": re.sub(r"^\[[^\]]*\]\s*", "", ev["title"]), "out": "발표값은 아직 넣지 않았습니다", "tone": "", "qqq": q, "y10": y, "note": ""})
    return sorted(out, key=lambda r: r["date"], reverse=True)


def macro_results_html(rows: list[dict]) -> str:
    cards = []
    for r in rows:
        day, when, _ = event_kst(r)
        color = "#4ade80" if r["qqq"] > 0 else "#f87171"
        cards.append(
            '<div class="cal-card" style="border-left:4px solid #475569;">'
            f'<div style="font-size:12px; color:#94a3b8;">{day.month}/{day.day}({"월화수목금토일"[day.weekday()]}) {when}' + (f' · {html.escape(r["tone"])}' if r["tone"] else "") + '</div>'
            f'<div style="font-size:14.5px; font-weight:700; margin:3px 0;">{html.escape(r["title"])}</div>'
            f'<div style="font-size:12.5px; color:#cbd5e1; line-height:1.5;">발표: {html.escape(r["out"])}</div>'
            f'<div style="font-size:12.5px; line-height:1.5;">그날 시장: <b style="color:{color};">{html.escape(reaction_text(r))}</b></div>'
            + (f'<div style="font-size:12px; color:#94a3b8; line-height:1.5;">{html.escape(r["note"])}</div>' if r["note"] else "") + '</div>')
    return "".join(cards)


def build_structured_briefing(
    analysis: dict,
    credit_diag: dict,
    indices: list[dict],
    kr_markets: list[dict],
    macros: list[dict],
    credits: list[dict],
    core_data: dict,
    watch_tickers: list[str],
    price_date: str,
    opt_source_str: str,
) -> str:
    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    valid_idx = [x for x in indices if x.get("ok")]
    valid_kr = [x for x in kr_markets if x.get("ok")]
    valid_mac = [m for m in macros if m.get("ok")]
    valid_crd = [c for c in credits if c.get("ok")]

    lines = [
        f"📌 [미국장 마감 데이터 자동 브리핑 | 정규장 기준: {price_date} (시간외 미반영 · 15분 지연)]",
        f"   옵션 기준: {opt_source_str} | 생성: {now_str}",
        "",
        f"■ 종합 분석: {analysis['view']['head']}",
        analysis["view"]["body"],
        *[f"· {name}: {text}" for name, text in (("뉴스", analysis["news_part"]), ("시장", analysis["market"]), ("신용", analysis["view"]["credit"])) if text],
        *[f"· 기사: {i['tag']}{i['title']} ({i['src']}) {i['link']}" for i in news_links(analysis["news"])],
        "",
        *([f"· 색이 바뀌는 조건: {analysis['view']['flip']}"] if analysis["view"]["flip"] else []),
        f"· 기본 시나리오: {analysis['base_case']}",
        f"· 반대 시나리오: {analysis['bear_case']}",
        f"· 판단 바꿀 조건: {analysis['flip_conds']}",
        f"· 다음 판정 일정: {analysis['next_events']}",
        *([f"· 확인 못한 항목(결론 미반영): {', '.join(analysis['missing'])}"] if analysis["missing"] else []),
        "",
        "■ 1. 지수 · 환율 · 거시 신호등",
        " · 미국 지수: " + (" / ".join([f"{x['label']} {x['val_str']}({x['chg_pct']:+.2f}%)" for x in valid_idx]) if valid_idx else "확인 못함"),
        " · 환율/국내: " + (" / ".join([f"{x['label']} {x['val_str']}({x['chg_pct']:+.2f}%)" for x in valid_kr]) if valid_kr else "확인 못함"),
        " · 거시: " + (" / ".join([f"{m['label']} {m['val_str']}({m['chg_str']})" for m in valid_mac]) if valid_mac else "확인 못함"),
        "",
        f"■ 2. 신용 스프레드 정밀 진단 ({credit_diag['regime']})",
        " · 3단 방화벽(FRED): " + (" / ".join([f"{c['status']} {c['label']} {c['val_str']}(1개월 {c['chg_1m_str']})" for c in valid_crd]) if valid_crd else "확인 못함"),
        f" · 진단: {credit_diag['headline'].replace('**', '')}",
        f" · 신용만 봤을 때 대응: {credit_diag['action_txt'].replace('**', '')}",
        "",
        "■ 3. 업종 강약 & 핵심 엇박자",
        f" · 조회된 {analysis['n_sec']}개 섹터 중 {analysis['up_cnt']}개 상승 · {analysis['dn_cnt']}개 하락",
        f" · 강세: {analysis['lead_sec']} | 부진: {analysis['lag_sec']}",
    ]
    for dv in analysis["divergences"]:
        lines.append(f" · 엇박자: {dv}")

    lines.extend(["", "■ 4. 관심 종목 (흐름 · 급락 빈도 · 옵션이 보는 범위)"])
    mixed_sources = len({core_data[sym][3].get("opt_state", "live") for sym in watch_tickers if sym in core_data}) > 1
    for sym in watch_tickers:
        if sym not in core_data:
            lines.append(f" · {sym}: 시세 확인 못함")
            continue
        sp, cg, _, sr, lr = core_data[sym]
        if not sr.get("price_live", True):
            lines.append(f" · {sym}: 시세 확인 못함 (판정 안 함)")
            continue
        st_b = status_of(sp, sr, None)
        risk = month_risk(sym, sr, lr)
        src_tag = f" · 옵션: {option_source_text(sr)}" if mixed_sources else ""
        lines.append(
            f" · {sym} ${sp:,.2f}({fmt_chg(cg, 1)}) [{st_b}] "
            + (f"| 한 달 안 10% 하락 과거 100번 중 약 {risk}번 " if risk is not None else "")
            + f"| 단기 범위 ${sr['em_low']:,.0f}–${sr['em_high']:,.0f} ({until_text(sr)}){src_tag}"
        )

    lines.extend([
        "",
        "■ 5. 추세(이평선) 요약",
        f" · 50·200일선 위: {', '.join(analysis['above_all']) if analysis['above_all'] else '없음'}",
        f" · 50·200일선 사이: {', '.join(analysis['between_ma']) if analysis['between_ma'] else '없음'}",
        f" · 50·200일선 아래: {', '.join(analysis['below_all']) if analysis['below_all'] else '없음'}",
        f" · 상장 초기(20일선 기준): {', '.join(analysis['short_only']) if analysis['short_only'] else '없음'}",
        "",
        "※ Yahoo Finance 지연 데이터 & FRED 공개 지표 기반 참고 자료이며 최종 투자 판단은 본인 책임입니다.",
    ])
    return "\n".join(lines)


def render_macro_cards_html(items: list[dict]) -> str:
    border_map = {0: "#22c55e", 1: "#f59e0b", 2: "#ef4444"}
    cards = []
    for m in items:
        bcol = border_map.get(m.get("level", 0), "#475569") if m.get("is_fred") else "#475569"
        if m.get("ok"):
            if m.get("is_fred"):
                sub_chg = f"1일 {m['chg_str']} · 1개월 {m['chg_1m_str']}"
                avg_diff = f"장기평균 {m['lt_avg']:,.0f}bp ({m['vs_avg']:+.0f}bp)"
                sub_line = f"{m['rule']} · {avg_diff}"
            else:
                sub_chg = f"전일 대비 {m['chg_str']}"
                sub_line = ""
            cards.append(
                f'<div class="macro-card" style="border:1px solid {bcol}; border-left:4px solid {bcol};">'
                f'<div style="font-size:11.5px; color:#94a3b8;">{html.escape(m["label"])}' + (f' · <b style="color:#f8fafc;">{m["status"]}</b>' if m.get("is_fred") else "") + '</div>'
                f'<div style="font-size:17.5px; font-weight:700; margin:2px 0;">{html.escape(m["val_str"])} '
                f'<span style="font-size:11.5px; color:#94a3b8; font-weight:400;">({html.escape(sub_chg)})</span></div>'
                f'<div style="font-size:10.5px; color:#64748b;">{html.escape(sub_line)}</div>'
                f'</div>'
            )
        else:
            cards.append(
                f'<div class="macro-card" style="border:1px solid #334155;">'
                f'<div style="font-size:11.5px; color:#94a3b8;">{html.escape(m["label"])}</div>'
                f'<div style="font-size:16px; color:#94a3b8;">⚪ 확인 못함</div></div>'
            )
    return (
        f'<div class="macro-grid">{"".join(cards)}</div>'
        f'<div style="font-size:11px; color:#94a3b8; margin-bottom:6px;">'
        f'※ 색은 신용 스프레드에만 (경계선·위험선 기준) · 금리·VIX·달러·유가는 숫자만 | 신용 지표는 FRED ICE BofA 공식 지수</div>'
    )


def render_credit_analysis_html(credit_diag: dict) -> str:
    bcol = {0: "#22c55e", 1: "#f59e0b", 2: "#ef4444"}.get(credit_diag.get("level", 0), "#475569") if credit_diag.get("ok") else "#475569"
    dt_str = f" · FRED 기준 {credit_diag['last_date']}" if credit_diag.get("last_date") else ""
    div_block = (
        f'<div style="margin-top:6px; padding:7px 9px; background:#1e293b; border-radius:8px; font-size:12.5px; color:#fde68a;">'
        f'⚡ <b>채권 vs 주식/금리 체크:</b> {html.escape(credit_diag["divergence_txt"])}</div>'
        if credit_diag.get("divergence_txt") else ""
    )
    trend_block = (
        f'<div style="margin-top:5px; font-size:12.5px; color:#cbd5e1;">📈 <b>최근 1개월 추세:</b> {md_bold_to_html(credit_diag["trend_txt"])}</div>'
        if credit_diag.get("trend_txt") else ""
    )
    return (
        f'<div class="credit-box" style="border-left:5px solid {bcol};">'
        f'<div style="font-size:12px; color:#94a3b8; margin-bottom:4px;">💳 <b>신용 스프레드 국면 진단</b>{html.escape(dt_str)}</div>'
        f'<div style="font-size:15px; font-weight:800; margin-bottom:6px;">{html.escape(credit_diag["regime"])}</div>'
        f'<div style="margin-bottom:6px;">{md_bold_to_html(credit_diag["headline"])}</div>'
        f'<div style="font-size:12.5px; color:#cbd5e1;">{md_bold_to_html(credit_diag["firewall_txt"])}</div>'
        f'{trend_block}'
        f'{div_block}'
        f'<div style="margin-top:7px; padding-top:7px; border-top:1px solid #334155; font-size:12.5px; color:#e2e8f0;">'
        f'🧭 <b>신용만 봤을 때 대응:</b> {md_bold_to_html(credit_diag["action_txt"])}</div>'
        f'</div>'
    )


def show_fred_status(info: dict):
    """신용 스프레드 아래에 키 넣는 법 · 실패 이유 · 출처 고지를 보여 준다."""
    code = info.get("code", "")
    if code in FRED_KEY_PROBLEMS:
        st.info(
            "🔑 **FRED 무료 키 넣는 법 (처음 한 번만)**\n\n"
            f"1. [FRED 키 페이지]({FRED_KEY_PAGE})에서 가입·로그인한 뒤 **Request API Key**를 눌러 32자 키를 복사합니다.\n"
            "2. [Streamlit 관리 화면](https://share.streamlit.io)에서 내 앱 옆 **⋮ → Settings → Secrets**를 열고, 맨 윗줄에 "
            "`fred_api_key = \"복사한 키\"`를 넣은 뒤 **Save**를 누릅니다.\n"
            "3. 1분쯤 뒤 맨 위 **🔄 주가·지표 새로고침**을 누릅니다.\n\n"
            "키는 GitHub나 채팅방에 올리지 마세요."
        )
    elif info.get("stale"):
        st.caption(f"⚠️ 방금 조회에 실패해 마지막으로 받은 값을 보여 줍니다 ({', '.join(info['stale'])}). {info['why']}")
    if code:
        st.caption(f"🔧 진단: {APP_VERSION} · FRED {code}")
    st.caption(f"출처: ICE Data Indices, LLC (FRED 경유) · {FRED_NOTICE}")


def render_code_wrapped(text: str, height: int | None = None):
    try:
        st.code(text, language="text", wrap_lines=True, **({"height": height} if height else {}))
    except TypeError:
        st.code(text, language="text")


# ==================== 실적 분석 (SEC 공시) ====================
# 자료: 회사가 미국 증권거래위원회(SEC)에 낸 분기·연간 보고서. 분기에 한 번만 바뀐다.
# 등록 종목은 아래 저장값을 바로 쓴다(요청 0번). 다른 종목과, 새 보고서가 나올 때가 지난 종목만 SEC에 1번 묻는다.
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBS_URL = "https://data.sec.gov/submissions/CIK{:010d}.json"  # 회사가 낸 서류 목록
SEC_DOC_URL = "https://www.sec.gov/Archives/edgar/data/{}/{}/{}-index.htm"  # 서류 한 건의 파일 목록
SEC_LIST_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={}&type=8-K&dateb=&owner=include&count=10"
SEC_REST_SEC = 600
EARN_TTL_SEC = 86400
EARN_STALE_DAYS = 110  # 분기가 끝나고 이만큼 지나면 다음 분기 보고서가 나왔을 수 있다
EARN_TAGS = {
    "rev": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenuesNetOfInterestExpense",
            "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "gp": ("GrossProfit",),
    "cost": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
    "oi": ("OperatingIncomeLoss",),
    "ni": ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"),
    "tax": ("IncomeTaxExpenseBenefit",),
    "eps": ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
    "lease": ("FinanceLeasePrincipalPayments",),
    "sbc": ("ShareBasedCompensation",),
    "new_fin": ("RightOfUseAssetObtainedInExchangeForFinanceLeaseLiability",),
    "new_op": ("RightOfUseAssetObtainedInExchangeForOperatingLeaseLiability",),
    "ar": ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"),
    "debt": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "cash": ("CashCashEquivalentsAndShortTermInvestments",),
    "cash_only": ("CashAndCashEquivalentsAtCarryingValue",),
    "short_inv": ("MarketableSecuritiesCurrent", "ShortTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"),
}
# 저장값(백만 달러, EPS만 달러). 영업이익은 SEC 원본(ANT는 상장 서류)이고 나머지는 StockAnalysis가 옮긴 공시값이다.
# NVDA·SPCX의 매출, GOOGL·AMZN·META·SPCX의 설비투자, 빅테크 4곳의 장기 차입금과 현금·단기투자는 SEC 원본과 대조했다 (MSFT 2026년 9월 현금만 Alpha Vantage).
# MU·MSFT는 관심종목이 아니어도 바로 볼 수 있게 저장해 둔다 (AI 투자 흐름을 볼 때 필요).
EARN_BASE_DATE = "2026-12-25"
EARN_COLS = ("end", "label", "rev", "gp", "oi", "ni", "eps", "cfo", "fcf", "ar", "debt", "cash")  # debt = 장기 차입금, cash = 현금·단기투자 (투자를 크게 하는 회사만)
EARN_BASE = {
    "NVDA": {"name": "엔비디아", "rows": [
        ("2026-10-25", "2027 Q3", 115844, 86676, 77520, 65287, 2.70, 48254, 43832, 81033),
        ("2026-07-26", "2027 Q2", 96221, 72142, 63734, 59688, 2.46, 24077, 21400, 63059),
        ("2026-04-26", "2027 Q1", 81615, 61157, 53536, 58321, 2.39, 50344, 48587, 40710),
        ("2026-01-25", "2026 Q4", 68127, 51093, 44299, 42960, 1.76, 36188, 34904, 38466),
        ("2025-10-26", "2026 Q3", 57006, 41849, 36010, 31910, 1.30, 23751, 22115, 33391),
        ("2025-07-27", "2026 Q2", 46743, 33853, 28440, 26422, 1.08, 15365, 13470, 27808),
        ("2025-04-27", "2026 Q1", 44062, 26668, 21638, 18775, 0.76, 27414, 26187, 22132),
        ("2025-01-26", "2025 Q4", 39331, 28723, 24034, 22091, 0.90, 16629, 15552, 23065),
        ("2024-10-27", "2025 Q3", 35082, 26156, 21869, 19309, 0.78, 17627, 16814, 17693)]},
    "GOOGL": {"name": "구글", "rows": [
        ("2026-09-30", "2026 Q3", 127577, 76158, 40576, 26468, 2.12, 42290, -9065, None, 125102, 265098),
        ("2026-06-30", "2026 Q2", 119796, 73853, 40770, 112193, 9.11, 39069, -5855, None, 98165, 242474),
        ("2026-03-31", "2026 Q1", 109896, 68625, 39696, 62578, 5.11, 45790, 10116, None, 77501, 126840),
        ("2025-12-31", "2025 Q4", 113829, 68062, 35934, 34455, 2.81, 52402, 24551, None, 46547, 126843),
        ("2025-09-30", "2025 Q3", 102346, 60977, 31228, 34979, 2.87, 48414, 24461, None, 21607, 98496),
        ("2025-06-30", "2025 Q2", 96428, 57389, 31271, 28196, 2.31, 27747, 5301, None, 23607),
        ("2025-03-31", "2025 Q1", 90234, 53873, 30606, 34540, 2.81, 36150, 18953, None, 10886),
        ("2024-12-31", "2024 Q4", 96469, 55856, 30972, 26536, 2.14, 39113, 24837, None, 10883),
        ("2024-09-30", "2024 Q3", 88268, 51794, 28521, 26301, 2.12, 30698, 17637, None)]},
    "AMZN": {"name": "아마존",
             "note": "프라임데이가 작년엔 3분기, 올해는 대부분 2분기에 열려 매출 증가율이 약 4%p 낮게 나왔습니다 (회사 발표).",
             "note_end": "2026-09-30", "rows": [
        ("2026-09-30", "2026 Q3", 201944, 107371, 28076, 20685, 1.89, 42422, -34837, None, 173125, 114226),
        ("2026-06-30", "2026 Q2", 200606, 104828, 27461, 62647, 5.75, 45387, -8821, None, 128894, 122988),
        ("2026-03-31", "2026 Q1", 181519, 94056, 23852, 30255, 2.78, 26032, -18171, None, 119074, 143089),
        ("2025-12-31", "2025 Q4", 213386, 103427, 24977, 21192, 1.95, 54459, 14937, None, 65648, 123029),
        ("2025-09-30", "2025 Q3", 180169, 91499, 17422, 21187, 1.95, 35525, 430, None, 50742, 94197),
        ("2025-06-30", "2025 Q2", 167702, 86893, 19171, 18164, 1.68, 32515, 332, None, 50718),
        ("2025-03-31", "2025 Q1", 155667, 78691, 18405, 17127, 1.59, 17015, -8004, None, 53374),
        ("2024-12-31", "2024 Q4", 187792, 88899, 21203, 20004, 1.86, 45636, 17802, None, 52623),
        ("2024-09-30", "2024 Q3", 158877, 77900, 17411, 15328, 1.43, 25971, 3351, None, 54890)]},
    "META": {"name": "메타", "rows": [
        ("2026-09-30", "2026 Q3", 64601, 51232, 12988, 9860, 3.83, 32785, -1157, None, 80922, 82449),
        ("2026-06-30", "2026 Q2", 60801, 49471, 18775, 15848, 6.18, 31862, 1746, None, 83664, 90260),
        ("2026-03-31", "2026 Q1", 56311, 46093, 22872, 26773, 10.44, 32226, 13229, None, 58748, 81180),
        ("2025-12-31", "2025 Q4", 59893, 48987, 24745, 22768, 8.88, 36214, 14831, None, 58744, 81592),
        ("2025-09-30", "2025 Q3", 51242, 42036, 20535, 2709, 1.05, 29999, 11170, None, 28834, 44448),
        ("2025-06-30", "2025 Q2", 47516, 39025, 20441, 18337, 7.14, 25561, 9023, None, 28832),
        ("2025-03-31", "2025 Q1", 42314, 34742, 17555, 16644, 6.43, 24026, 11085, None, 28829),
        ("2024-12-31", "2024 Q4", 48385, 39546, 23364, 20838, 8.02, 27988, 13563, None, 28826),
        ("2024-09-30", "2024 Q3", 40589, 33214, 17350, 15688, 6.03, 24724, 16466, None, 28823)]},
    "PLTR": {"name": "팔란티어", "rows": [
        ("2026-09-30", "2026 Q3", 2313, 1930, 1084.8, 1128, 0.44, 1205, 1197, None),
        ("2026-06-30", "2026 Q2", 1935, 1639, 912.0, 1062, 0.41, 1216, 1202, None),
        ("2026-03-31", "2026 Q1", 1633, 1417, 754.0, 870.5, 0.34, 899.2, 891.8, None),
        ("2025-12-31", "2025 Q4", 1407, 1191, 575.4, 608.7, 0.23, 777.3, 764.0, None),
        ("2025-09-30", "2025 Q3", 1181, 973.8, 393.3, 475.6, 0.18, 507.7, 500.9, None),
        ("2025-06-30", "2025 Q2", 1004, 810.8, 269.3, 326.7, 0.13, 539.3, 531.6, None),
        ("2025-03-31", "2025 Q1", 883.9, 710.9, 176.0, 214.0, 0.08, 310.3, 304.1, None),
        ("2024-12-31", "2024 Q4", 827.5, 653.0, 11.0, 79.0, 0.03, 460.3, 457.2, None),
        ("2024-09-30", "2024 Q3", 725.5, 578.9, 113.1, 143.5, 0.06, 419.8, 415.8, None)]},
    "ANET": {"name": "아리스타", "rows": [
        ("2026-09-30", "2026 Q3", 3658, 2326, 1642.4, 1560, 1.22, 1201, 1100, 2327.8),
        ("2026-06-30", "2026 Q2", 3036, 1910, 1378.0, 1213, 0.95, 1083, 1053, 2266.2),
        ("2026-03-31", "2026 Q1", 2709, 1677, 1157.8, 1023, 0.80, 1694, 1639, 1923.8),
        ("2025-12-31", "2025 Q4", 2488, 1564, 1032.9, 955.8, 0.75, 1262, 1225, 1886.9),
        ("2025-09-30", "2025 Q3", 2308, 1490, 978.2, 853.0, 0.67, 1268, 1238, 1489.4),
        ("2025-06-30", "2025 Q2", 2205, 1439, 986.2, 888.8, 0.70, 1200, 1176, 1623.6),
        ("2025-03-31", "2025 Q1", 2005, 1276, 858.8, 813.8, 0.64, 641.7, 613.3, 1435.9),
        ("2024-12-31", "2024 Q4", 1930, 1231, 799.6, 801.0, 0.63, 1031, 1019, None),
        ("2024-09-30", "2024 Q3", 1811, 1162, 785.3, 748.0, 0.58, 1175, 1168, None)]},
    "SPCX": {"name": "스페이스X", "rows": [
        ("2026-09-30", "2026 Q3", 14575, 9103, 2791, 4404, 0.35, 9631, -9962, None),
        ("2026-06-30", "2026 Q2", 7814, 4319, -143, -541, -0.09, 2419, -15943, None),
        ("2026-03-31", "2026 Q1", 4694, 2306, -1943, -4276, None, 1047, -9067, None),
        ("2025-09-30", "2025 Q3", 5576, 2871, -273, -1054, -0.36, 3769, -3112, None),
        ("2025-06-30", "2025 Q2", 4071, 1789, -970, -1008, -0.34, -376, -3201, None),
        ("2025-03-31", "2025 Q1", 4067, 2105, 27, -528, -0.18, 727, -3413, None)]},
    "ANT": {"name": "앤트로픽", "from": "상장 서류를 StockAnalysis가 정리한 값",
            "note": "순손실 233억 달러는 대부분 전환사채 등의 평가손실(219억 달러)입니다. 숫자는 상장 서류 기준이고, 첫 분기 보고서는 아직 없습니다.",
            "note_end": "2026-09-30", "rows": [
        ("2026-09-30", "2026 Q3", 16956, 14524, -567, -23291, -10.68, 2640, 2197, None),
        ("2026-06-30", "2026 Q2", 11555, 10365, 974, -66309, -32.75, 1965, 1724, None),
        ("2026-03-31", "2026 Q1", 4731, 3541, -1667, -14439, -7.13, 1965, 1724, None),
        ("2025-12-31", "2025 Q4", 2040, 1063, -2836, -16858, -9.04, -613, -633, None),
        ("2025-09-30", "2025 Q3", 1382, 605, -3089, -12138, -6.59, -511, -604, None),
        ("2025-06-30", "2025 Q2", 787, 277.5, -1200, -6377, -3.57, -756.5, -765.5, None),
        ("2025-03-31", "2025 Q1", 376, -133.5, -935, -6592, -3.63, -756.5, -765.5, None)]},
    "MU": {"name": "마이크론", "rows": [
        ("2026-12-03", "2027 Q1", 63613, 55165, 52763, 47211, 41.19, 48248, 35038, 43528),
        ("2026-09-03", "2026 Q4", 54229, 47047, 43751, 37701, 32.85, 43973, 32863, 36197),
        ("2026-05-28", "2026 Q3", 41456, 35056, 33318, 28243, 24.67, 25388, 17562, 31025),
        ("2026-02-26", "2026 Q2", 23860, 17755, 16135, 13785, 12.07, 11903, 5516, 17314),
        ("2025-11-27", "2026 Q1", 13643, 7646, 6136, 5240, 4.60, 8411, 3022, 10184),
        ("2025-08-28", "2025 Q4", 11315, 5054, 3654, 3201, 2.83, 5730, 72, 9265),
        ("2025-05-29", "2025 Q3", 9301, 3508, 2169, 1885, 1.68, 4609, 1671, 7436),
        ("2025-02-27", "2025 Q2", 8053, 2963, 1773, 1583, 1.41, 3942, -113, 6504),
        ("2024-11-28", "2025 Q1", 8709, 3348, 2174, 1870, 1.67, 3244, 38, 7423)]},
    "MSFT": {"name": "마이크로소프트", "rows": [
        ("2026-09-30", "2027 Q1", 92279, 62559, 45915, 36629, 4.92, 58000, 18633, None, 31090, 64509),
        ("2026-06-30", "2026 Q4", 90007, 60482, 40603, 35766, 4.81, 55441, 19639, None, 31067, 76843),
        ("2026-03-31", "2026 Q3", 82886, 56058, 38398, 31778, 4.27, 46679, 15803, None, 31423, 78272),
        ("2025-12-31", "2026 Q2", 81273, 55295, 38275, 38458, 5.16, 35758, 5882, None, 35425, 89456),
        ("2025-09-30", "2026 Q1", 77673, 53630, 37961, 27747, 3.72, 45057, 25663, None, 35376, 102005),
        ("2025-06-30", "2025 Q4", 76441, 52427, 34323, 27233, 3.65, 42647, 25568, None, 40152),
        ("2025-03-31", "2025 Q3", 70066, 48147, 32000, 25824, 3.46, 37044, 20299, None, 39882),
        ("2024-12-31", "2025 Q2", 69632, 47833, 31653, 24108, 3.23, 22291, 6487, None, 39722),
        ("2024-09-30", "2025 Q1", 65585, 45486, 30552, 24667, 3.30, 34180, 19257, None, 42868)]},
}
# 회사가 밝힌 일회성 비용(백만 달러). 영업이익을 비교할 때 빼고, 뺐다는 사실을 화면에 적는다.
EARN_ONEOFF = {
    "META": {"2026-09-30": (9890, "미국 주 검찰 합의금 98.9억 달러")},
    "GOOGL": {"2025-09-30": (3500, "EU 과징금 35억 달러")},
    "AMZN": {"2025-09-30": (4300, "미국 공정위(FTC) 합의금 25억 달러와 퇴직 비용 18억 달러")},
}
# 다음 실적의 시장 예상(야후 컨센서스, EARN_BASE_DATE에 저장). 매출은 백만 달러, 순서는 평균·최저·최고. past는 최근 EPS가 예상을 넘은 정도(%), weeks는 보통(13주)과 다른 분기
EARN_NEXT = {
    "NVDA": {"q": "2027-01-31", "weeks": 14, "day": "2027-02-24", "eps": (2.87, 2.54, 3.11), "rev": (130445, 116668, 138004), "past": (5.3, 5.5, 6.2, 8.3)},
    "GOOGL": {"q": "2026-12-31", "day": "2027-02-03", "eps": (3.25, 2.90, 3.72), "rev": (142260, 139000, 148055), "past": (7.0, 91.6, 214.2, -29.5)},
    "AMZN": {"q": "2026-12-31", "day": "2027-02-04", "eps": (2.49, 2.36, 2.80), "rev": (245002, 242221, 247472), "past": (-0.5, 68.2, 215.1, -3.5)},
    "META": {"q": "2026-12-31", "day": "2027-01-27", "eps": (8.72, 8.23, 9.65), "rev": (75194, 74010, 76065), "past": (8.0, 56.8, -14.4, -29.3)},
    "PLTR": {"q": "2026-12-31", "day": "2027-02-01", "eps": (0.52, 0.50, 0.59), "rev": (2673, 2650, 2772), "past": (8.6, 18.1, 18.5, 8.4)},
    "ANET": {"q": "2026-12-31", "day": "2027-02-09", "eps": (1.29, 1.26, 1.37), "rev": (3973, 3914, 4131), "past": (8.2, 7.7, 15.2, 11.0)},
    "SPCX": {"q": "2026-12-31", "day": "2027-02-09", "eps": (0.36, 0.07, 0.75), "rev": (22784, 19095, 25201), "past": (68.9, 112.5)},
    "ANT": {"q": "2026-12-31", "day": "", "eps": (-0.17, -0.58, 0.31), "rev": (20440, 19062, 24289), "past": ()},
    "MU": {"q": "2027-03-04", "day": "2027-03-24", "eps": (43.59, 43.01, 44.50), "rev": (68549, 67268, 70826), "past": (33.2, 21.4, 5.0, 3.9)},
    "MSFT": {"q": "2026-12-31", "day": "2027-01-27", "eps": (4.85, 4.78, 4.97), "rev": (96665, 95582, 97868), "past": (5.7, 4.9, 11.8, 3.6)},
}
# 회사가 직접 밝힌 가이던스 (EARN_BASE_DATE에 저장). 새 실적이 나오면 화면에서 사라지고, SEC 이메일이 있으면 새 발표문에서 자동으로 읽는다
EARN_GUIDE = {
    "NVDA": {"day": "2026-11-17", "rev": (126100, 133900), "more": ["매출총이익률 71–72% 예상 (지난 분기 74.8%)", "중국 데이터센터 매출은 넣지 않은 숫자"], "src": "https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-third-quarter-fiscal-2027"},
    "GOOGL": {"day": "2026-10-28", "rev": None, "more": ["분기 매출 전망은 내지 않는 회사", "2026년 설비투자 1,950–2,050억 달러, 2027년에는 크게 더 늘린다고 밝힘"]},
    "AMZN": {"day": "2026-10-29", "rev": (240000, 247000), "more": ["영업이익 285–335억 달러 예상 (1년 전 250억 달러)", "2026년 설비투자 약 2,200억 달러"], "src": "https://www.sec.gov/Archives/edgar/data/0001018724/000101872426000038/amzn-20260930xex991.htm"},
    "META": {"day": "2026-10-21", "rev": (73000, 76000), "more": ["2026년 설비투자 1,350–1,450억 달러 (리스 상환 포함)", "2026년 총비용 1,750–1,790억 달러"], "src": "https://investor.atmeta.com/investor-news/press-release-details/2026/Meta-Reports-Third-Quarter-2026-Results/default.aspx"},
    "PLTR": {"day": "2026-11-02", "rev": (2649, 2653), "more": ["조정 영업이익 16.4억 달러 예상", "2026년 전체 매출 전망을 85.3억 달러로 올림"], "src": "https://www.sec.gov/Archives/edgar/data/1321655/000132165526000045/a2026q3ex991pressrelease.htm"},
    "ANET": {"day": "2026-11-03", "rev": (3900, 4000), "more": ["조정 영업이익률 48–49% 예상", "2027년 매출 약 185억 달러 예상 (38–40% 증가)"], "src": "https://www.sec.gov/Archives/edgar/data/0001596532/000159653226000252/ex991q326-earningsrelease.htm"},
    "SPCX": {"day": "2026-10-20", "rev": None, "more": ["4분기 설비투자 350–400억 달러 예상 (지난 분기 196억 달러)", "매출 가이던스는 확인하지 못함"]},
    "ANT": {"day": "", "rev": None, "more": ["회사 가이던스는 확인하지 못함"]},
    "MU": {"day": "2026-12-17", "rev": (66500, 69500), "more": ["매출총이익률 약 87% 예상 (지난 분기 86.7%)", "조정 EPS 43.5달러 안팎 (위아래 1달러)"], "src": "https://www.sec.gov/Archives/edgar/data/0000723125/000072312526000042/a2027q1ex991-pressrelease.htm"},
    "MSFT": {"day": "2026-10-28", "rev": (96000, 97100), "more": ["분기 설비투자 500억 달러 이상, 2026년 약 1,700억 달러 (리스 포함)"]},
}
# 지난 분기들에 회사가 냈던 매출 가이던스의 중간값(백만 달러). 실제 매출과 견줘 이 회사가 평소 얼마나 넘기는지 본다
EARN_BEAT = {
    "NVDA": {"2026-04-26": 78000, "2026-07-26": 91000, "2026-10-25": 108000},
    "PLTR": {"2026-03-31": 1534, "2026-06-30": 1799, "2026-09-30": 2162},
    "ANET": {"2026-09-30": 3300},
}
# AI 투자 흐름: 빅테크가 쓰는 설비투자가 납품 회사의 매출이 된다. 분류와 의존도는 2026-12-25 기준 저장값
AI_BIG4 = ("GOOGL", "AMZN", "META", "MSFT")
AI_SPENDERS = set(AI_BIG4) | {"GOOG", "ORCL", "SPCX", "CRWV", "NBIS"}
AI_MEMORY = {"MU", "SNDK", "WDC", "STX"}
AI_SUPPLIERS = {
    "NVDA": "매출의 **52%가 대형 클라우드**, 41%가 AI 전문 클라우드와 기업 고객입니다 (2027회계연도 3분기). 엔비디아는 뒤쪽 고객 일부의 자금 조달 위험을 언급했습니다. 이쪽 부담은 우량채보다 위의 하이일드·CCC 칸에 먼저 나타날 수 있습니다.",
    "ANET": "**고객 두 곳이 매출의 42%**입니다 (2025년). 예전 공시에 적힌 이름은 마이크로소프트와 메타입니다.",
    "MU": "매출의 **약 3분의 2가 데이터센터**에서 나옵니다. 다만 매출의 10%를 넘는 고객은 없습니다 (2027회계연도 1분기).",
    **{s: "" for s in ("AVGO", "AMD", "MRVL", "SMCI", "DELL", "VRT", "CRDO", "COHR", "LITE", "SNDK", "WDC", "STX", "AMAT", "LRCX", "KLAC")},
}
AI_PLAN = {"until": "2027-01-27", "text": "네 곳이 밝힌 2026년 투자 계획은 합쳐서 약 7,300억 달러로, 2025년(약 3,760억)의 두 배쯤입니다. 구글은 2027년에 크게 더 늘린다고 했습니다 (10월 발표)."}
AI_MEMORY_NOTE = "메모리는 호황과 불황을 오가는 업종이라, 실적이 가장 좋을 때가 고점인 경우가 많았습니다. 마이크론 영업이익률이 5년 최고였던 분기는 2009–2025년에 11번 있었고, 발표 뒤 1년 주가는 7번 내렸습니다 (중간값 −12%, 나머지 분기는 +38%)."
# 계약은 했지만 아직 시작하지 않은 리스(백만 달러, 2026년 9월 말 분기 보고서). 장기 차입금에는 안 잡히고 자동으로 받을 수 없는 숫자다
AI_LEASES = {"GOOGL": 130500, "AMZN": 164922, "META": 355730, "MSFT": 364600}
AI_LEASE_UNTIL = "2027-05-01"
# ---- 투자 지분 (앤트로픽·스페이스X): 평가손익은 순이익에, 상장된 주식은 현금·단기투자에 섞여 들어간다. 본업을 보려고 따로 뺀다 ----
STAKE_CASH_SYMS = {"GOOGL", "GOOG", "AMZN"}  # 상장 지분이 현금·단기투자에 크게 섞일 수 있는 회사
# 앤트로픽 주식 수(백만 주). 상장 서류(최종 투자설명서 424B4, 2026-11)에 적힌 만큼이고, all=False는 그 밖의 보유량이 공개되지 않아 실제로는 더 많을 수 있는 회사
STAKE_ANT = {
    "AMZN": {"name": "아마존", "sh": 1920.5, "all": True, "q": "10–12월"},
    "GOOGL": {"name": "구글", "sh": 1774.9, "all": True, "q": "10–12월"},
    "NVDA": {"name": "엔비디아", "sh": 120.5, "all": False, "q": "11–1월"},
    "AMD": {"name": "AMD", "sh": 30.1, "all": False, "q": "10–12월"},
    "MSFT": {"name": "마이크로소프트", "sh": 12.0, "all": False, "q": "10–12월"},
    "AVGO": {"name": "브로드컴", "sh": 12.0, "all": False, "q": "11–1월"},
    "MU": {"name": "마이크론", "sh": 12.0, "all": False, "q": "9–11월부터"},
}
STAKE_ANT_UNTIL = "2027-06-01"  # 매도나 추가 전환으로 달라질 수 있어 이 날이 지나면 주식 수를 숨긴다
STAKE_BOOK = {"CRM": ("세일즈포스", 5100), "ZM": ("줌", 3134.5)}  # 주식 수 대신 10월 말 장부가(백만 달러)만 알려진 회사
STAKE_SYMS = set(STAKE_ANT) | set(STAKE_BOOK) | {"GOOG"}
STAKE_CHECKED = "2026-09-30"  # 이 분기까지는 현금에 섞인 지분을 확인했다. 새 분기 보고서를 확인하면 아래 STAKE_CASH에 금액을 넣는다 (없으면 0)
STAKE_CASH = {"GOOGL": {"2026-09-30": 75200, "2026-06-30": 94000}}  # 현금·단기투자에 든 스페이스X 주식 (백만 달러)
STAKE_NOTE = {
    "GOOGL": ("2026-09-30", "9월 말 비상장 지분 장부가는 약 1,282억 달러이고 대부분 한 회사입니다 (보고서에 이름은 없고 앤트로픽으로 추정). 비상장 지분에서 올해 9개월 동안 난 평가이익 1,163억 달러는 이미 순이익에 들어갔습니다 (상장 전 스페이스X 몫 포함). 이와 따로 단기투자에 매도 제한이 걸린 스페이스X 주식 752억 달러가 있습니다."),
    "AMZN": ("2026-09-30", "9월 말 장부가는 앤트로픽 우선주 925억 달러, 전환사채 1,462억 달러입니다. 올해 9개월 우선주 평가이익 약 628억 달러는 이미 순이익에 들어갔고, 전환사채 평가이익 1,403억 달러는 아직 들어가지 않았습니다. 주식으로 바뀌는 만큼 순이익으로 넘어옵니다. 위 주식 수에 없는 전환사채가 약 15.6억 주어치 남아 있고, 지분 12% 한도 안에서 분기 말마다 바뀝니다. 올해 오픈AI 우선주에도 500억 달러를 투자했습니다."),
    "NVDA": ("2026-10-25", "8–10월 순이익에 지분 이익 18억 달러가 들어 있습니다. 분기가 끝난 뒤 11월에 한 비상장 지분에서 127억 달러 이익이 났고(앤트로픽으로 보도됨), 이는 다음 실적에 들어갑니다."),
    "MSFT": ("2026-09-30", "순이익에는 오픈AI 지분(약 24%) 손익도 섞입니다 (7–9월 이익 2.7억 달러, 1년 전 손실 41억 달러). 회사가 오픈AI 손익을 빼고 발표한 순이익은 364억 달러로 1년 전보다 18% 늘었습니다. 보고서에 앤트로픽 지분 금액은 없습니다."),
    "MU": ("2026-12-03", "9–11월 순이익에 상장 지분 평가이익 15억 달러가 들어 있습니다. 회사가 이름을 밝혔는지는 확인하지 못했습니다."),
}
# 금융리스 원금 상환과 주식 보상(백만 달러, 최근 분기와 1년 전). 회사 공시 숫자이고, 확인하지 못한 회사는 비워 둔다
EARN_LEASE = {
    "GOOGL": {"2026-09-30": 1110, "2025-09-30": 92},
    "AMZN": {"2026-09-30": 433, "2025-09-30": 351},
    "META": {"2026-09-30": 964, "2025-09-30": 545},
    "MSFT": {"2026-09-30": 1000, "2025-09-30": 639},
}
# 그 분기에 새로 시작한 리스 자산(백만 달러): 금융리스, 운용리스. 구글·아마존·마이크로소프트는 보고서 원문과 대조했고, 메타는 분기 보고서에 이 금액을 싣지 않아 비워 둔다
EARN_NEW_FIN = {
    "GOOGL": {"2026-09-30": 2085, "2025-09-30": 383},
    "AMZN": {"2026-09-30": 1472, "2025-09-30": 977},
    "MSFT": {"2026-09-30": 5192, "2025-09-30": 9147},
}
EARN_NEW_OP = {
    "GOOGL": {"2026-09-30": 3263, "2025-09-30": 1061},
    "AMZN": {"2026-09-30": 7407, "2025-09-30": 5057},
    "MSFT": {"2026-09-30": 6523, "2025-09-30": 1417},
}
CAPEX_NOTE = {
    "GOOGL": ("2026-09-30", "받았지만 아직 대금을 내지 않은 설비가 9월 말 359억 달러입니다 (1년 전 146억 달러). 12개월 이하 단기 리스로 앞으로 낼 돈도 약 60억 달러 있습니다. 둘 다 위 숫자에는 없습니다."),
    "MSFT": ("2026-09-30", "이와 따로 기타 투자로 129억 달러가 나갔습니다 (1년 전 62억 달러). 늘어난 이유는 주로 부품 구매 지원이라고 회사가 설명했습니다. 위 숫자에는 없습니다."),
    "AMZN": ("2026-09-30", "받았지만 아직 대금을 내지 않은 설비가 올해 9개월 동안 215억 달러 늘었습니다 (1년 전 같은 기간 48억 달러). 위 숫자에는 없고, 앞으로 현금으로 나갈 돈입니다."),
    "META": ("2026-09-30", "받았지만 아직 대금을 내지 않은 설비가 9월 말 211억 달러입니다 (1년 전 91억 달러). 위 숫자에는 없고, 앞으로 현금으로 나갈 돈입니다."),
}
EARN_SBC = {
    "GOOGL": {"2026-09-30": 8630, "2025-09-30": 6368},
    "AMZN": {"2026-09-30": 5406, "2025-09-30": 4847},
    "META": {"2026-09-30": 7363, "2025-09-30": 5556},
    "MSFT": {"2026-09-30": 3134, "2025-09-30": 2983},
    "NVDA": {"2026-10-25": 2088, "2025-10-26": 1654},
    "MU": {"2026-12-03": 461, "2025-11-27": 290},
    "PLTR": {"2026-09-30": 318.9, "2025-09-30": 172.3},
    "ANET": {"2026-09-30": 138.1, "2025-09-30": 127.9},
}
EARN_TAX = {  # 분기 법인세 (백만 달러). 지분을 뺀 순이익을 어림할 때 그 분기의 실제 세율로 쓴다
    "GOOGL": {"2026-09-30": 5887, "2026-06-30": 26560, "2026-03-31": 14834, "2025-12-31": 4662, "2025-09-30": 9008},
    "AMZN": {"2026-09-30": 6180, "2026-06-30": 18199, "2026-03-31": 9560, "2025-12-31": 4946, "2025-09-30": 6910},
    "MSFT": {"2026-09-30": 9324, "2026-06-30": 8281, "2026-03-31": 7562, "2025-12-31": 9788, "2025-09-30": 6554},
    "NVDA": {"2026-10-25": 13730, "2026-07-26": 11819, "2026-04-26": 11582, "2026-01-25": 7438, "2025-10-26": 6026},
    "MU": {"2026-12-03": 8038, "2026-09-03": 6583, "2026-05-28": 4978, "2026-02-26": 2371, "2025-11-27": 829},
}
# 신용 스프레드 저장값 %, ago = 석 달 전 (우량채 · 하이일드 · CCC)
IG, HY, CCC = "BAMLC0A0CM", "BAMLH0A0HYM2", "BAMLH0A3HYC"
SPREAD_BASE = {
    IG: {"date": "2026-12-23", "now": 0.96, "ago": 0.84},
    HY: {"date": "2026-12-23", "now": 3.55, "ago": 3.12},
    CCC: {"date": "2026-12-23", "now": 13.32, "ago": 11.79},
}
# 은행·보험사 표시: 이 항목이 있으면 현금흐름과 외상값은 뜻이 달라 비교하지 않는다
EARN_FIN_TAGS = ("NoninterestIncome", "InterestAndDividendIncomeOperating", "InterestExpenseDeposits", "PremiumsEarnedNet")
EARN_ETFS = INDEX_ETFS | set(SECTOR_ETFS) | {"TQQQ", "SQQQ", "QLD", "SOXL", "SOXS", "SMH", "SOXX", "SCHD", "JEPI", "JEPQ", "TLT", "GLD", "SLV", "ARKK", "VT", "VUG", "VTV"}


def _days_between(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _sec_quarters(facts: list[dict]) -> dict:
    """SEC 숫자 목록 → {분기 끝: 값}. 3개월 값이 없으면 누적값끼리 빼서 구한다 (4분기 = 연간 − 9개월)."""
    best = {}
    for f in facts:
        s, e = f.get("start"), f.get("end")
        if not s or not e or f.get("val") is None:
            continue
        stamp = (f.get("filed") or "", f.get("accn") or "")  # 같은 기간이면 나중에 낸(고친) 값이 이긴다
        if (s, e) not in best or stamp >= best[(s, e)][0]:
            best[(s, e)] = (stamp, float(f["val"]))
    spans = [(s, e, _days_between(s, e), v) for (s, e), (_, v) in best.items()]
    out = {e: v for s, e, d, v in spans if 75 <= d <= 125}  # 12주·16주 분기를 쓰는 회사도 있다
    starts = {e: s for s, e, d, v in spans if 75 <= d <= 125}
    derived = {}
    for s, e, d, v in spans:
        if not 125 < d <= 380:
            continue
        if e not in out:  # 앞 누적값(시작일이 같고 석 달 먼저 끝난 것)을 뺀다
            prev = [pv for ps, pe, pd_, pv in spans if abs(_days_between(ps, s)) <= 4 and 75 <= _days_between(pe, e) <= 125]
            if prev:
                derived[e] = v - prev[0]
        elif 165 <= d <= 195:  # 새로 상장한 회사: 반기 − 2분기 = 1분기
            q1_end = (date.fromisoformat(starts[e]) - timedelta(days=1)).isoformat()
            derived.setdefault(q1_end, v - out[e])
    return {**derived, **out}


def parse_company_facts(j: dict) -> dict | None:
    """SEC 회사 자료 전체에서 최근 9개 분기만 뽑는다 (백만 달러)."""
    gaap = (j.get("facts") or {}).get("us-gaap") or {}

    def items(tag: str, eps: bool = False) -> list:
        units = (gaap.get(tag) or {}).get("units") or {}
        return units.get("USD/shares" if eps else "USD") or []

    series = {}
    for key, tags in EARN_TAGS.items():
        merged = {}
        for tag in tags:
            facts = items(tag, key == "eps")
            if key in ("ar", "debt", "cash", "cash_only", "short_inv"):  # 기간이 아니라 그날의 잔액
                got = {}
                for f in sorted(facts, key=lambda x: x.get("filed") or ""):
                    if f.get("end") and f.get("val") is not None:
                        got[f["end"]] = float(f["val"])
            else:
                got = _sec_quarters(facts)
            for e, v in got.items():
                # 설비투자는 큰 쪽, 매출은 앞 항목이 일부만 담은 것처럼 훨씬 작을 때만 바꾼다
                if e not in merged or (key == "capex" and v > merged[e]) or (key == "rev" and v > merged[e] * 1.5):
                    merged[e] = v
        series[key] = merged
    base = series["rev"] or series["ni"]
    if not base:
        return None
    ends = sorted(base, reverse=True)[:9]
    # 회계연도·분기 이름은 최신 분기 보고서의 것만 믿고, 이전 분기는 거꾸로 센다 (비교용으로 다시 실린 숫자에는 엉뚱한 이름이 붙어 있다)
    own = [f for tag in EARN_TAGS["rev"] + EARN_TAGS["ni"] for f in items(tag) if f.get("end") == ends[0] and f.get("fy") and f.get("fp")]
    own.sort(key=lambda f: f.get("filed") or "")
    fy, fp = (int(own[0]["fy"]), str(own[0]["fp"])) if own else (0, "")
    q0 = fy * 4 + {"Q1": 0, "Q2": 1, "Q3": 2, "Q4": 3, "FY": 3}.get(fp, 0)
    mil = lambda v: None if v is None else v / 1e6

    def cash_at(e: str) -> float | None:
        """현금·단기투자. 합계 항목이 없으면 현금과 단기투자를 더하고, 단기투자를 공시하는 회사인데 그 분기만 빠졌으면 비워 둔다."""
        whole, only, inv = (series[k].get(e) for k in ("cash", "cash_only", "short_inv"))
        if whole is not None or only is None:
            return whole
        return only + inv if inv is not None else (None if series["short_inv"] else only)

    rows = []
    for e in ends:
        k = q0 - round(_days_between(e, ends[0]) / 91.3)
        rev, cost, gp = series["rev"].get(e), series["cost"].get(e), series["gp"].get(e)
        cfo, capex = series["cfo"].get(e), series["capex"].get(e)
        rows.append({
            "end": e, "label": f"{k // 4} Q{k % 4 + 1}" if fy else "",
            "rev": mil(rev), "gp": mil(gp if gp is not None else (rev - cost if rev is not None and cost is not None else None)),
            "oi": mil(series["oi"].get(e)), "ni": mil(series["ni"].get(e)), "eps": series["eps"].get(e), "tax": mil(series["tax"].get(e)),
            "cfo": mil(cfo), "fcf": mil(cfo - capex) if cfo is not None and capex is not None else None, "ar": mil(series["ar"].get(e)), "debt": mil(series["debt"].get(e)), "cash": mil(cash_at(e)),
            "lease": mil(series["lease"].get(e)), "sbc": mil(series["sbc"].get(e)),
            "new_fin": mil(series["new_fin"].get(e)), "new_op": mil(series["new_op"].get(e)),
        })
    name = re.sub(r"\s*/.*$", "", str(j.get("entityName") or "")).strip()
    fin = any(str(f.get("end") or "") >= ends[-1] for tag in EARN_FIN_TAGS for f in items(tag))
    return {"name": name.title() if name.isupper() else name, "rows": rows, "fin": fin, "filed": own[0].get("filed", "") if own else ""}


def sec_mail() -> str:
    """Secrets에 넣은 이메일 (모양이 맞을 때만)"""
    m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", find_secret("sec_email"))
    return m.group(0) if m and not m.group(0).lower().endswith("example.com") else ""


def _sec_get(url: str, as_json: bool = True) -> tuple[dict | bytes | None, str]:
    """SEC에 1번 묻는다. SEC 규칙에 따라 이용자 이메일을 밝혀야 해서, 없으면 묻지 않는다."""
    mail = sec_mail()
    if not mail:
        return None, "no_email"
    if _resting("sec"):
        return None, _market_store()["cik"].get("why", "blocked")
    why, pause = "error", 60
    try:
        _count("sec")
        req = urllib.request.Request(url, headers={
            "User-Agent": f"option-radar/{APP_VERSION} personal-use app {mail}", "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read(60_000_000)
        raw = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        return json.loads(raw) if as_json else raw, "ok"
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, "none"
        if e.code in (403, 429):
            why, pause = "blocked", SEC_REST_SEC
    except Exception:
        pass
    _market_store()["cik"]["why"] = why
    _rest("sec", pause)
    return None, why


def _sec_cik(symbol: str) -> tuple[int | None, str]:
    """티커 → SEC 회사 번호. 전체 목록을 하루 한 번까지만 받는다."""
    book = _market_store()["cik"]
    if symbol not in book.get("map", {}) and time.time() - book.get("ts", 0.0) > EARN_TTL_SEC:
        j, status = _sec_get(SEC_TICKERS_URL)
        if j is None:
            return None, status
        book["map"] = {str(v["ticker"]).upper(): int(v["cik_str"]) for v in j.values()}
        book["ts"] = time.time()
    cik = book.get("map", {}).get(symbol)
    return cik, "ok" if cik else "none"


def saved_earnings(symbol: str) -> dict | None:
    b = EARN_BASE.get(symbol)
    if not b:
        return None
    return {"name": b["name"], "rows": [{**dict(zip(EARN_COLS, r)), "tax": EARN_TAX.get(symbol, {}).get(r[0]), "lease": EARN_LEASE.get(symbol, {}).get(r[0]), "sbc": EARN_SBC.get(symbol, {}).get(r[0]), "new_fin": EARN_NEW_FIN.get(symbol, {}).get(r[0]), "new_op": EARN_NEW_OP.get(symbol, {}).get(r[0])} for r in b["rows"]], "note": b.get("note", ""), "note_end": b.get("note_end", ""), "src": "base", "filed": ""}


def earnings_age(data: dict) -> int:
    """마지막 분기가 끝난 지 며칠 됐는지"""
    return (datetime.now(US_TZ).date() - date.fromisoformat(data["rows"][0]["end"])).days


def get_earnings(symbol: str, ask: bool = True, force: bool = False) -> tuple[dict | None, str]:
    """실적 자료와 상태. 저장값이 아직 최신이면 SEC에 묻지 않는다."""
    store = _market_store()
    base, hit = saved_earnings(symbol), store["earn"].get(symbol)
    known = (hit or {}).get("data") or base
    if ask and (force or known is None or earnings_age(known) > EARN_STALE_DAYS):
        with store["earn_lock"]:
            hit = store["earn"].get(symbol)
            wait = EARN_TTL_SEC if hit and hit["why"] in ("ok", "none") else 60
            if force or not hit or time.time() - hit["ts"] > wait:
                cik, why = _sec_cik(symbol)
                data = None
                if cik:
                    j, why = _sec_get(SEC_FACTS_URL.format(cik))
                    data = parse_company_facts(j) if j else None
                    if j and not data:
                        why = "foreign"
                if data:
                    data["src"] = "sec"
                    if base:
                        data.update(name=base["name"], note=base["note"], note_end=base["note_end"])
                        kept = {r["end"]: r for r in base["rows"]}
                        for r in data["rows"]:  # SEC 자료에 없는 칸은 저장값으로 채운다
                            r.update({k: v for k, v in kept.get(r["end"], {}).items() if r.get(k) is None})
                store["earn"][symbol] = hit = {"ts": time.time(), "why": why, "data": data or (hit or {}).get("data")}
    data = (hit or {}).get("data")
    if data and base and data["rows"][0]["end"] < base["rows"][0]["end"]:
        data = base
    return data or base, (hit or {}).get("why", "ok")


# ---------- 숫자 읽기 ----------
def usd_kr(v: float | None) -> str:
    """백만 달러 → '1,158억 달러'"""
    if v is None:
        return "-"
    x = v / 100.0
    return f"{x:,.0f}억 달러" if abs(x) >= 100 else f"{x:,.1f}억 달러"


def _year_ago(rows: list[dict], i: int) -> dict | None:
    if i >= len(rows):
        return None
    return next((r for r in rows[i + 1:] if abs(_days_between(r["end"], rows[i]["end"]) - 365) <= 12), None)


def _growth(now: float | None, then: float | None) -> float | None:
    return (now - then) / then * 100.0 if now is not None and then is not None and then > 0 else None


def _vs_year_ago(g: float | None) -> str:
    return f"1년 전의 {_pct_kr(g)}" if g is not None and g >= 400 else f"1년 전보다 {_pct_kr(g)}"


def _pct_kr(g: float | None) -> str:
    return "비교 불가" if g is None else (f"{g / 100 + 1:,.0f}배" if g >= 400 else f"{g:+.0f}%")


def _stake_key(symbol: str) -> str:
    return "GOOGL" if symbol == "GOOG" else symbol


def cash_without_stakes(symbol: str, row: dict) -> tuple[float | None, float, bool]:
    """(지분을 뺀 현금·단기투자, 뺀 지분, 확인했는지). 확인하지 못한 새 분기는 공시 그대로 두고 False."""
    cash, sym = row.get("cash"), _stake_key(symbol)
    known = STAKE_CASH.get(sym, {}).get(row.get("end"))
    if cash is None or known is None:
        return cash, 0.0, cash is None or sym not in STAKE_CASH_SYMS or row["end"] <= STAKE_CHECKED
    return cash - known, known, True


def core_profit(symbol: str, row: dict) -> tuple[float, float | None] | None:
    """투자 지분을 뺀 순이익과 EPS(추정) = (영업이익 + 알려진 일회성 비용) × (1 − 그 분기 실제 세율). 이자 손익도 같이 빠진다."""
    oi, ni, tax = row.get("oi"), row.get("ni"), row.get("tax")
    if oi is None or ni is None or tax is None or ni + tax <= 0 or not 0 <= tax / (ni + tax) <= 0.5:
        return None  # 세율이 비정상인 분기는 어림하지 않는다
    core = (oi + EARN_ONEOFF.get(_stake_key(symbol), {}).get(row["end"], (0,))[0]) * ni / (ni + tax)
    return core, row["eps"] * core / ni if row.get("eps") is not None and ni > 0 else None


def ant_stake_text(symbol: str) -> str:
    """앤트로픽을 얼마나 들고 있는지. 앤트로픽 주가가 이미 받아져 있으면 지금 가치도 적는다 (새로 묻지 않는다)."""
    key = _stake_key(symbol)
    if datetime.now(US_TZ).date().isoformat() >= STAKE_ANT_UNTIL:
        return ""
    if key in STAKE_BOOK:
        return f"앤트로픽 지분 장부가 약 {usd_kr(STAKE_BOOK[key][1])} (2026년 10월 말, 외부 분석)"
    own = STAKE_ANT.get(key)
    if not own:
        return ""
    px, more = price_row("ANT"), "" if own["all"] else " 이상"
    worth = f", 지금 주가(${px['spot']:,.2f})로 약 {usd_kr(own['sh'] * px['spot'])}{more}" if px else ""
    return f"앤트로픽 {own['sh'] / 100:,.1f}억 주{more}{worth} (2026년 11월 상장 서류 기준)"


def ant_holders_md() -> str:
    """앤트로픽 지분을 가진 상장사 표"""
    if datetime.now(US_TZ).date().isoformat() >= STAKE_ANT_UNTIL:
        return ""
    px = price_row("ANT")
    out = ["| 회사 | 앤트로픽 주식 | 지금 가치 | 상장 후 주가가 처음 반영되는 분기 |", "|---|---|---|---|"]
    for sym, own in STAKE_ANT.items():
        more = "" if own["all"] else " 이상"
        out.append(f"| {own['name']} ({sym}) | {own['sh'] / 100:,.1f}억 주{more} | {'약 ' + usd_kr(own['sh'] * px['spot']) + more if px else '-'} | {own['q']} |")
    for sym, (name, book) in STAKE_BOOK.items():
        out.append(f"| {name} ({sym}) | 확인 못함 | 10월 말 장부가 약 {usd_kr(book)} | 11–1월 |")
    return "\n".join(out)


def core_line(symbol: str, data: dict) -> str:
    """한 줄 비교: 공시 순이익과 지분을 뺀 순이익의 1년 전 대비"""
    if symbol not in STAKE_SYMS:
        return ""
    now, ago = data["rows"][0], _year_ago(data["rows"], 0) or {}
    c0, c1 = core_profit(symbol, now), core_profit(symbol, ago) if ago else None
    if not c0:
        return ""
    vs = lambda g: f" ({_vs_year_ago(g)})" if g is not None else ""
    return f"순이익 공시 {usd_kr(now['ni'])}{vs(_growth(now['ni'], ago.get('ni')))} → 투자 지분 제외 약 {usd_kr(c0[0])}{vs(_growth(c0[0], c1[0] if c1 else None))}"


def core_card_html(symbol: str, data: dict) -> str:
    """공시 그대로의 실적과 투자 지분을 뺀 실적을 분기별로 나란히"""
    line = core_line(symbol, data)
    if not line:
        return ""
    cell = 'style="padding:5px 4px; text-align:right; border-top:1px solid rgba(148,163,184,0.25);"'
    body, once = "", False
    for r in data["rows"][:5]:
        c = core_profit(symbol, r)
        if not c:
            continue
        star = r["end"] in EARN_ONEOFF.get(_stake_key(symbol), {})
        once = once or star
        eps, core_eps = ("-" if v is None else f"${v:,.2f}" for v in (r.get("eps"), c[1]))
        body += (
            f'<tr><td {cell.replace("right", "left")}>{html.escape(r["label"] or r["end"])}</td><td {cell}>{usd_kr(r["ni"]).replace(" 달러", "")}</td>'
            f'<td {cell}><b>{usd_kr(c[0]).replace(" 달러", "")}{"*" if star else ""}</b></td><td {cell}>{eps}</td><td {cell}><b>{core_eps}</b></td></tr>'
        )
    texts = [line]
    held = ant_stake_text(symbol)
    if held:
        texts.append(f"투자 지분 (현금 아님): {held}")
    day, t = STAKE_NOTE.get(_stake_key(symbol), ("", ""))
    if day == data["rows"][0]["end"]:
        texts.append(t)
    if symbol == "AVGO":
        texts.append("브로드컴은 이자 비용이 커서, 이자까지 빼는 이 방식으로는 지분 제외 값이 실제보다 높게 나옵니다.")
    foot = "지분 제외 = 영업이익에서 그 분기 실제 세율만큼 뺀 추정치. 지분 손익뿐 아니라 이자 손익도 빠지며, 증권사 예상 EPS와 바로 비교할 수 없습니다. 종합 판정은 영업이익으로 하므로 이 값과 무관합니다." + (" * 일회성 비용도 제외." if once else "")
    head = "".join(f'<th style="padding:4px; text-align:{"left" if not i else "right"}; color:#94a3b8; font-weight:600;">{h}</th>' for i, h in enumerate(("분기", "순이익<br>공시", "순이익<br>지분 제외", "EPS<br>공시", "EPS<br>지분 제외")))
    return (
        '<div class="stock-card"><div style="font-size:15px; font-weight:800; margin-bottom:6px;">🧩 공시 실적 vs 투자 지분 제외 (추정)</div>'
        f'<table style="width:100%; border-collapse:collapse; font-size:12.5px;"><tr>{head}</tr>{body}</table>'
        + "".join(f'<div style="font-size:12.5px; color:#cbd5e1; margin-top:6px; line-height:1.5;">{html.escape(x)}</div>' for x in texts)
        + f'<div style="font-size:11px; color:#94a3b8; margin-top:6px; line-height:1.5;">{foot}</div></div>'
    )


def fcf_views(data: dict) -> list[tuple]:
    """남은 현금을 리스 상환, 주식 보상까지 각각 뺀 값: (이름, 뺀 금액, 이번 분기, 1년 전). 자료가 없는 줄은 만들지 않는다."""
    now, ago = data["rows"][0], _year_ago(data["rows"], 0) or {}
    if now.get("fcf") is None or data.get("fin"):
        return []
    less = lambda row, key: row["fcf"] - row[key] if row.get("fcf") is not None and row.get(key) is not None else None
    out = [(name, now[key], less(now, key), less(ago, key))
           for key, name in (("lease", "리스 상환까지 뺀 값"), ("sbc", "주식 보상을 뺀 값 (참고)")) if now.get(key)]
    return [("지금 기준 (잉여현금흐름)", None, now["fcf"], ago.get("fcf"))] + out if out else []


def fcf_card_html(data: dict) -> str:
    views = fcf_views(data)
    if not views:
        return ""
    cell = 'style="padding:5px 4px; text-align:right; border-top:1px solid rgba(148,163,184,0.25);"'
    short = lambda v: usd_kr(v).replace(" 달러", "")
    body = "".join(
        f'<tr><td {cell.replace("right", "left")}>{html.escape(name)}</td><td {cell}>{short(cut)}</td><td {cell}><b>{short(v0)}</b></td><td {cell}>{short(v1)}</td></tr>'
        for name, cut, v0, v1 in views)
    head = "".join(f'<th style="padding:4px; text-align:{"left" if not i else "right"}; color:#94a3b8; font-weight:600;">{h}</th>' for i, h in enumerate(("기준", "뺀 금액", "이번 분기", "1년 전")))
    now, texts = data["rows"][0], []
    if now.get("lease"):
        texts.append("리스 상환은 이번 분기에 실제로 갚은 원금만입니다. 새로 맺은 리스 금액은 들어 있지 않아 실제 투자 부담은 더 클 수 있습니다.")
        if now["fcf"] >= 0 > now["fcf"] - now["lease"]:
            texts.append("⚠️ 리스 상환까지 빼면 남은 현금이 마이너스로 바뀝니다.")
    if now.get("sbc"):
        texts.append("주식 보상은 현금이 나가지 않지만 주식 수가 늘어 기존 주주 몫이 줄어듭니다. 비용으로 볼지는 의견이 갈려 참고로만 보여 줍니다.")
    return (
        '<div class="stock-card"><div style="font-size:15px; font-weight:800; margin-bottom:6px;">🏦 남은 현금 자세히 보기</div>'
        f'<table style="width:100%; border-collapse:collapse; font-size:12.5px;"><tr>{head}</tr>{body}</table>'
        + "".join(f'<div style="font-size:12.5px; color:#cbd5e1; margin-top:6px; line-height:1.5;">{html.escape(x)}</div>' for x in texts)
        + '<div style="font-size:11px; color:#94a3b8; margin-top:6px; line-height:1.5;">두 값은 지금 기준에서 각각 따로 뺀 것입니다. 종합 판정에는 넣지 않았습니다.</div></div>'
    )


def capex_views(data: dict) -> list[tuple]:
    """설비투자를 현금 → 새 금융리스 포함 → 새 운용리스까지 포함으로 넓혀 본 값: (이름, 더한 금액, 이번 분기, 1년 전). 새 금융리스를 공개하지 않는 회사는 갚은 리스 원금을 대신 더한다."""
    now, ago = data["rows"][0], _year_ago(data["rows"], 0) or {}

    def total(row: dict, keys: tuple) -> float | None:
        vals = [row.get("cfo"), row.get("fcf")] + [row.get(k) for k in keys]
        return None if any(v is None for v in vals) else vals[0] - vals[1] + sum(vals[2:])

    out = [(name, now.get(keys[-1]) if keys else None, total(now, keys), total(ago, keys))
           for keys, name in (((), "현금 설비투자"), (("new_fin",), "+ 새 금융리스"), (("new_fin", "new_op"), "+ 새 운용리스 (참고)"))]
    if out[1][2] is None:
        out = [out[0], ("+ 갚은 리스 원금", now.get("lease"), total(now, ("lease",)), total(ago, ("lease",)))]
    return [v for v in out if v[2] is not None] if out[1][2] is not None else []


def capex_card_html(data: dict, symbol: str = "") -> str:
    views = capex_views(data)
    if not views:
        return ""
    cell = 'style="padding:5px 4px; text-align:right; border-top:1px solid rgba(148,163,184,0.25);"'
    short = lambda v: usd_kr(v).replace(" 달러", "")
    grow = lambda v0, v1: "-" if _growth(v0, v1) is None else f"{_growth(v0, v1):+.0f}%"
    body = "".join(
        f'<tr><td {cell.replace("right", "left")}>{html.escape(name)}</td><td {cell}>{short(add)}</td><td {cell}><b>{short(v0)}</b></td><td {cell}>{grow(v0, v1)}</td></tr>'
        for name, add, v0, v1 in views)
    head = "".join(f'<th style="padding:4px; text-align:{"left" if not i else "right"}; color:#94a3b8; font-weight:600; white-space:nowrap;">{h}</th>' for i, h in enumerate(("기준", "더한 금액", "합계", "1년 전보다")))
    now, ago = data["rows"][0], _year_ago(data["rows"], 0) or {}
    texts, paid = [], now.get("new_fin") is None  # paid: 새 리스 금액이 없어 갚은 원금으로 대신한 경우
    if now["cfo"] > 0:
        old = f" (1년 전 {views[1][3] / ago['cfo'] * 100:.0f}%)" if views[1][3] is not None and ago["cfo"] > 0 else ""
        texts.append(f"영업현금흐름과 견주면 현금 설비투자는 {views[0][2] / now['cfo'] * 100:.0f}%, 리스까지 넣으면 {views[1][2] / now['cfo'] * 100:.0f}%{old}입니다." + ("" if paid else " 리스는 지금 한꺼번에 내는 돈이 아니라 앞으로 나눠 갚을 돈입니다."))
    if paid:
        texts.append("이 회사는 새로 시작한 리스 금액을 찾을 수 없어, 이번 분기에 갚은 리스 원금을 대신 더했습니다. 새 리스를 더한 다른 회사 표와 바로 비교할 수 없고, 실제 투자 부담은 이보다 클 수 있습니다.")
    day, t = CAPEX_NOTE.get(symbol, ("", ""))
    if day == now["end"]:
        texts.append(t)
    if len(views) == 3 and ago.get("new_fin") is not None and ago.get("new_op") is not None and now["new_fin"] < ago["new_fin"] and now["new_op"] > ago["new_op"]:
        texts.append("새 금융리스는 줄고 새 운용리스는 늘었습니다. 금융리스만 보면 투자가 실제보다 덜 늘어난 것처럼 보일 수 있어 운용리스까지 넣은 줄도 같이 보세요.")
    foot = "그 분기에 낸 현금 설비투자에 갚은 금융리스 원금을 더한 값입니다." if paid else "그 분기에 낸 현금 설비투자에 새로 시작한 리스를 더한 어림값입니다. 회사가 발표하는 설비투자는 대금을 내는 시점이 달라 이 값과 다를 수 있습니다. 운용리스에는 사무실·매장도 섞입니다."
    return (
        f'<div class="stock-card"><div style="font-size:15px; font-weight:800; margin-bottom:6px;">🏗️ {"설비투자 (리스 상환 포함)" if paid else "리스 포함 설비투자"}</div>'
        f'<table style="width:100%; border-collapse:collapse; font-size:12.5px;"><tr>{head}</tr>{body}</table>'
        + "".join(f'<div style="font-size:12.5px; color:#cbd5e1; margin-top:6px; line-height:1.5;">{html.escape(x)}</div>' for x in texts)
        + f'<div style="font-size:11px; color:#94a3b8; margin-top:6px; line-height:1.5;">{foot} 종합 판정에는 넣지 않았습니다.</div></div>'
    )


def analyze_earnings(data: dict, symbol: str = "") -> dict:
    """분기 숫자 → 신호등. 1년 전 같은 분기와 비교한다 (계절 영향을 줄이려고)."""
    rows = data["rows"]
    now, ago = rows[0], _year_ago(rows, 0) or {}
    prev_g = _growth(rows[1]["rev"], (_year_ago(rows, 1) or {}).get("rev")) if len(rows) > 1 else None
    checks, warn, notes = [], [], []

    def add(icon, title, value, sub, light):
        checks.append({"icon": icon, "title": title, "value": value, "sub": sub, "light": light})

    g = _growth(now["rev"], ago.get("rev"))
    if g is not None:
        slow = prev_g is not None and g < prev_g - max(5.0, abs(prev_g) * 0.2)
        light = "🔴" if g < 0 else ("🟡" if slow else "🟢")
        add("📦", "매출", usd_kr(now["rev"]), _vs_year_ago(g) + (f" (직전 분기엔 {_pct_kr(prev_g)})" if prev_g is not None else ""), light)
        if slow and g >= 0:
            warn.append(f"매출 성장 속도가 {_pct_kr(prev_g)}에서 {_pct_kr(g)}로 느려졌습니다.")

    # 영업이익을 따로 내지 않는 회사(은행·보험·일부 제약·정유)는 순이익으로 본다. 알려진 일회성 비용은 빼고 비교한다.
    by_ni = now.get("oi") is None or (ago and ago.get("oi") is None)
    key, word = ("ni", "순이익") if by_ni else ("oi", "영업이익")
    once = {} if by_ni else EARN_ONEOFF.get(symbol, {})
    profit = lambda r: r[key] + once.get(r["end"], (0,))[0] if r and r.get(key) is not None else None
    margin = lambda r: profit(r) / r["rev"] * 100.0 if profit(r) is not None and r.get("rev") else None
    used = [r for r in (now, ago) if r.get("end") in once]
    tail = " · 일회성 제외" if used else ""
    m0, m1 = margin(now), margin(ago)
    if m0 is not None and m1 is not None:
        d = round(m0, 1) - round(m1, 1)
        light = ("🟡" if d >= 1 else "🔴") if m0 < 0 else ("🟢" if d >= 1 else ("🔴" if d <= -1 else "🟡"))
        add("⚙️", word + "률", f"{m0:.1f}%", f"1년 전 {m1:.1f}% ({d:+.1f}%p){tail}", light)
        if light == "🔴":
            warn.append(f"{word}률이 {m1:.1f}%에서 {m0:.1f}%로 떨어졌습니다.")

    o0, o1 = profit(now), profit(ago)
    if o0 is not None and o1 is not None:
        og = _growth(o0, o1)
        if o0 >= 0 and o1 < 0:
            light, sub = "🟢", f"1년 전 {usd_kr(o1)} → 흑자 전환"
        elif o0 < 0:
            light, sub = ("🟡", f"1년 전 {usd_kr(o1)} → 적자 축소") if o1 < 0 and o0 > o1 else ("🔴", f"1년 전 {usd_kr(o1)} → 적자")
        else:
            light, sub = ("🟢" if og is None or og >= 5 else ("🔴" if og <= -5 else "🟡")), _vs_year_ago(og)
        add("💵", "순이익" if by_ni else "영업이익 (본업)", usd_kr(o0), sub + tail, light)
        for r in used:
            y, _, q = (r.get("label") or r["end"]).partition(" Q")
            notes.append(f"{y}년 {q}분기 비용에 들어간 {once[r['end']][1]}는 일회성이라 빼고 비교했습니다 (공시 그대로면 영업이익 {_pct_kr(_growth(now['oi'], ago['oi']))}).")

    f0, f1 = now.get("fcf"), ago.get("fcf")
    if f0 is not None and not data.get("fin"):
        capex = now["cfo"] - f0 if now.get("cfo") is not None else None
        capex1 = ago["cfo"] - f1 if ago.get("cfo") is not None and f1 is not None else None
        light = "🔴" if f0 < 0 else ("🟢" if f1 is None or f0 >= f1 * 0.9 else "🟡")
        add("🏦", "남은 현금 (잉여현금흐름)", usd_kr(f0), " · ".join(([f"1년 전 {usd_kr(f1)}"] if f1 is not None else []) + ([f"설비투자 {usd_kr(capex)}"] if capex else [])), light)
        if f0 < 0:
            if capex and now["cfo"] > 0:
                up = f" 설비투자는 1년 전 {usd_kr(capex1)} → {usd_kr(capex)}." if capex1 and capex > capex1 else ""
                warn.append(f"번 현금보다 설비투자가 많아 현금이 {usd_kr(abs(f0))} 모자랐습니다.{up}")
            else:
                warn.append(f"본업과 설비투자를 합쳐 현금이 {usd_kr(abs(f0))} 빠져나갔습니다.")

    dso = lambda r: r["ar"] / r["rev"] * 91.0 if r and r.get("ar") and r.get("rev") else None
    d0, d1 = dso(now), dso(ago)
    if d0 is not None and d1 is not None and not data.get("fin"):
        diff = round(d0) - round(d1)
        add("🧾", "외상값 회수 기간", f"{d0:.0f}일", f"1년 전 {d1:.0f}일 ({diff:+.0f}일)", "🟢" if diff <= 5 else ("🟡" if diff <= 10 else "🔴"))
        if diff > 10:
            warn.append(f"외상값 회수 기간이 {d1:.0f}일에서 {d0:.0f}일로 길어졌습니다.")

    if data.get("note") and data.get("note_end") == now["end"]:
        notes.append(data["note"])
    if symbol in AI_MEMORY:
        notes.append(AI_MEMORY_NOTE)
    n0, raw = now.get("ni"), now.get("oi")
    if n0 is not None and raw and not notes and not (0.5 <= n0 / raw <= 1.1 and raw > 0):
        warn.append(f"순이익({usd_kr(n0)})이 영업이익({usd_kr(raw)})과 많이 다릅니다. 투자 평가손익이나 세금이 섞인 것이니 본업은 영업이익으로 보세요.")

    score = sum({"🟢": 1, "🔴": -1}.get(c["light"], 0) for c in checks)
    if len(checks) < 3:
        verdict = "⚪ 비교 자료 부족"
    elif score >= (3 if len(checks) >= 4 else 2):
        verdict = "🟢 좋아지는 실적"
    elif score <= -1:
        verdict = "🔴 나빠지는 신호"
    else:
        verdict = "🟡 엇갈리는 실적"
    return {"checks": checks, "verdict": verdict, "warn": warn, "notes": notes, "growth": g, "margin": m0, "now": now, "by_ni": by_ni, "once": bool(used)}


def quarter_kr(row: dict) -> str:
    y, _, q = (row.get("label") or "").partition(" Q")
    end = date.fromisoformat(row["end"])
    if not q:
        return f"{row['end']} 마감 분기"
    cal = end - timedelta(days=10)  # 며칠 어긋나는 달력(52·53주)까지 감안한 실제 달력 분기
    same = (int(y), int(q)) == (cal.year, (cal.month - 1) // 3 + 1)
    return f"{y}{'년' if same else '회계연도'} {q}분기 ({end.month}/{end.day} 마감)"


def earnings_summary(symbol: str, data: dict, a: dict) -> list[str]:
    """3초 요약 (한 줄에 하나씩)"""
    now, g = a["now"], a["growth"]
    if g is None:
        grew = "입니다."
    elif g >= 400:
        grew = f"로 1년 전의 **{_pct_kr(g)}**입니다."
    else:
        grew = f"로 1년 전보다 **{abs(g):.0f}% {'늘었습니다' if g >= 0 else '줄었습니다'}.**"
    first = f"{quarter_kr(now)} 매출은 **{usd_kr(now['rev'])}**{grew}"
    if a["margin"] is not None:
        head = "매출 100달러마다 세금까지 내고" if a["by_ni"] else "매출 100달러마다 본업에서"
        if a["once"] and now["end"] in EARN_ONEOFF.get(symbol, {}):
            head = "일회성 비용을 빼면 " + head
        first += f" {head} **{a['margin']:.0f}달러**를 남겼습니다." if a["margin"] >= 0 else f" {head} **{abs(a['margin']):.0f}달러씩 손해**를 봤습니다."
    return [first] + ["⚠️ " + w for w in a["warn"][:3]] + ["📌 " + n for n in a["notes"]]


def usd_eps(v: float) -> str:
    return f"{'-' if v < 0 else ''}${abs(v):,.2f}"


def usd_range(lo: float, hi: float) -> str:
    a, b = usd_kr(lo).replace("억 달러", ""), usd_kr(hi)
    return f"약 {b}" if a == b.replace("억 달러", "") else f"{a}–{b}"


def _doc_text(raw: bytes) -> str:
    """발표문 HTML → 한 줄 글 (줄표는 -로 통일)"""
    t = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", raw.decode("utf-8", "replace"))
    t = re.sub(r"(?i)</?(?:span|font|b|i|u|a|em|strong|sup|sub)\b[^>]*>", "", t)  # 낱말 중간에 끼는 태그는 붙인다
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", re.sub(r"[\u2010-\u2015\u2212]", "-", t))


def read_guidance(text: str, last_rev: float | None) -> tuple[float, float] | None:
    """실적 발표문에서 '다음 분기 전체 매출' 전망의 아래·위 값을 찾는다 (백만 달러). 확실하지 않으면 None."""
    if not last_rev or last_rev <= 0:
        return None
    size = lambda v, unit: float(v.replace(",", "")) * (1000.0 if (unit or "").lower().startswith("b") else 1.0)
    year = r"(?:\s*-?\s*(?:of\s+)?(?:the\s+)?(?:fiscal\s+)?(?:year\s+)?(?:FY\s?)?['’]?(?:20)?\d{2}\b)?"  # 분기 뒤에 붙는 해는 분기와 한 덩어리로 본다
    quarter = r"(?:(?:first|second|third|fourth)(?:[- ]fiscal)?[- ]quarter|\bF?Q[1-4]|\b[1-4]Q)" + year + r"|\bquarter\b"
    money = r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(billion|million|[BM]\b)?"
    rx = r"\b(?:revenues?|net sales)\b([^.;$]{0,90}?)" + money + r"(?:\s*,?\s*(plus or minus|\+\s?/\s?-|±|-|to|and)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(billion|million|percent|%|[BM]\b)?)?"
    for m in re.finditer(rx, text, re.I):
        link, x, ux, sep, y, uy = m.groups()
        before = text[max(0, m.start() - 260):m.start()]
        around = before + " " + link
        if not re.search(r"expect|outlook|guidance|forecast|anticipat|project", around, re.I) or re.search(r"\b(?:from|increas\w*|grew|was|were|decreas\w*|compared|above|below|ahead|beat|topped|surpass\w*|versus|vs|exceed\w*)\b", link, re.I):
            continue  # 지난 실적을 적은 문장
        if re.search(r"(?:center|software|commercial|government|subscription|products?|services?|cloud|segment|advertising|semiconductors?|solutions|licen[sc]e|hardware)\s*$", before, re.I):
            continue  # 사업부 하나의 매출
        spans = re.findall(rf"({quarter})|(full[- ]year|fiscal year|for the year|\bFY\s?\d{{2,4}})", around, re.I)
        if not spans or not spans[-1][0]:
            continue  # 한 해 전망이거나 기간을 알 수 없다
        pct = uy in ("%", "percent", "Percent")
        if sep and re.match(r"plus|\+|±", sep, re.I):
            mid = size(x, ux)
            gap = mid * float(y) / 100.0 if pct else size(y, uy or ux)
            lo, hi = mid - gap, mid + gap
        elif sep and not pct and (sep.lower() != "and" or re.search(r"between\s*$", link, re.I)):
            lo, hi = size(x, ux or uy), size(y, uy or ux)
        elif re.search(r"(?:guidance of|expected to be|to be|\bof)\s+(?:approximately|about|around)\s*$", link, re.I):
            lo = hi = size(x, ux)
        else:
            continue
        if 0 < lo <= hi and (hi - lo) <= 0.25 * lo and 0.5 <= (lo + hi) / 2 / last_rev <= 2.0:
            return lo, hi
    return None


def fetch_guidance(symbol: str, last_rev: float | None) -> dict | None:
    """SEC에 올라온 가장 최근 실적 발표문에서 회사 가이던스를 읽는다. 이메일이 있을 때만, 종목당 6시간에 1번 (요청 3개)."""
    store = _market_store()
    if not sec_mail():
        return None
    with store["earn_lock"]:
        hit = store["guide"].get(symbol)
        if hit and time.time() - hit["ts"] < (21600 if hit["ok"] else SEC_REST_SEC):
            return hit["data"]
        data, ok = None, False
        cik, _ = _sec_cik(symbol)
        subs = _sec_get(SEC_SUBS_URL.format(cik))[0] if cik else None
        if subs:
            new = (subs.get("filings") or {}).get("recent") or {}
            spot = next((i for i, (form, items) in enumerate(zip(new.get("form", []), new.get("items", []))) if form == "8-K" and "2.02" in (items or "")), None)
            ok = spot is None  # 실적 발표문을 따로 내지 않는 회사
            if spot is not None:
                acc = new["accessionNumber"][spot]
                page, _ = _sec_get(SEC_DOC_URL.format(cik, acc.replace("-", ""), acc), as_json=False)
                rows = re.findall(r"(?is)<tr\b.*?</tr>", page.decode("utf-8", "replace")) if page else []
                docs = [re.search(r'href="(/Archives/[^"]+\.(?:htm|html|txt))"', r, re.I) for r in rows if re.search(r">\s*EX-99", r)]
                docs = [d.group(1) for d in docs if d]
                if docs:
                    url = "https://www.sec.gov" + docs[0]
                    body, _ = _sec_get(url, as_json=False)
                    if body:
                        ok, data = True, {"day": new["filingDate"][spot], "rev": read_guidance(_doc_text(body), last_rev), "more": [], "src": url, "auto": True}
                elif page:
                    ok = True
        store["guide"][symbol] = {"ts": time.time(), "ok": ok, "data": data or (hit or {}).get("data")}
        return store["guide"][symbol]["data"]


def guide_beats(symbol: str, rows: list[dict]) -> list[float]:
    """지난 가이던스 중간값보다 실제 매출이 몇 % 높았는지 (오래된 분기부터). 저장해 둔 가이던스도 그 분기 실적이 나오면 이력이 된다."""
    mids = dict(EARN_BEAT.get(symbol, {}))
    nxt, guide = EARN_NEXT.get(symbol), EARN_GUIDE.get(symbol)
    if nxt and guide and guide["rev"]:
        mids[nxt["q"]] = sum(guide["rev"]) / 2
    real = {r["end"]: r["rev"] for r in rows}
    return [(real[q] / mid - 1) * 100.0 for q, mid in sorted(mids.items()) if real.get(q)]


def _quarter_before(day: str, last: str) -> str:
    """그날 발표하는 분기의 마지막 날. 숫자가 있는 마지막 분기(last)에서 13주씩 더해 어림한다 (발표는 분기가 끝나고 며칠 뒤부터)."""
    q, limit = date.fromisoformat(last), date.fromisoformat(day) - timedelta(days=5)
    while q + timedelta(days=91) <= limit:
        q += timedelta(days=91)
    return q.isoformat()


def next_report(symbol: str, data: dict | None, events: list[dict], ask: bool = False) -> dict | None:
    """다음 실적: 발표 예상일, 시장 예상(야후), 회사 가이던스(저장값, 없으면 SEC 발표문). ask일 때만 새로 묻는다.
    발표 직후에는 야후·저장값·발표문이 서로 다른 분기를 말할 수 있어, 분기가 맞는 것만 남긴다."""
    if not data:
        return None
    today = datetime.now(US_TZ).date()
    yesterday, last = (today - timedelta(days=1)).isoformat(), data["rows"][0]["end"]
    base, guide = EARN_NEXT.get(symbol), EARN_GUIDE.get(symbol)
    hit = _market_store()["est"].get(symbol)
    if ask and (not base or (today - date.fromisoformat(EARN_BASE_DATE)).days >= 3):
        due = ((hit or {}).get("data") or {}).get("date") or (base or {}).get("day") or ""
        hit = fetch_estimates(symbol, 3600 if due and due <= today.isoformat() else 43200)  # 발표일이 되면 1시간에 1번까지
    live = (hit or {}).get("data")
    now = live if live and (live["eps"] is not None or live["rev"]) and (not live["date"] or live["date"] >= yesterday) else None
    done = max([last] + [p["q"] for p in (live or {}).get("past", []) if p["q"] and p["q"] < today.isoformat()])  # 발표가 끝난 마지막 분기
    reported = lambda q: _days_between(q, done) >= -12
    aim = _quarter_before(now["date"], last) if now and now["date"] else ""  # 야후 예상치가 말하는 분기
    if aim and reported(aim):
        now, aim = None, ""  # 이미 발표된 분기의 예상치가 아직 남아 있는 것
    if base and (reported(base["q"]) or (aim and _days_between(base["q"], aim) > 45) or (base["day"] or (date.fromisoformat(base["q"]) + timedelta(days=60)).isoformat()) < yesterday):
        base = guide = None  # 저장해 둔 분기는 이미 발표됐다
    told = ""
    if not guide:
        guide = fetch_guidance(symbol, data["rows"][0]["rev"]) if ask else (_market_store()["guide"].get(symbol) or {}).get("data")
        if guide:
            told = (date.fromisoformat(_quarter_before(guide["day"], last)) + timedelta(days=91)).isoformat()  # 발표문이 말하는 다음 분기
            if guide["day"] <= last or _days_between(guide["day"], today.isoformat()) > 110 or reported(told) or (aim and _days_between(told, aim) > 45):
                guide, told = None, ""  # 지난 발표문
            elif aim and _days_between(aim, told) > 45:
                now, aim = None, ""  # 발표문이 더 새것이고 야후는 아직 지난 분기 예상치다
    if now:
        eps, rev, day, sure = (now["eps"], now["eps_lo"], now["eps_hi"]), tuple(None if v is None else v / 1e6 for v in (now["rev"], now["rev_lo"], now["rev_hi"])), now["date"], now["sure"]
        asof = kst_text(hit["ts"], "%m/%d")
    elif base:
        eps, rev, day, sure, asof = base["eps"], base["rev"], base["day"], False, EARN_BASE_DATE[5:].replace("-", "/")
    else:
        eps, rev, day, sure, asof = (None,) * 3, (None,) * 3, "", False, ""
    q_end = base["q"] if base else aim or told or (date.fromisoformat(done) + timedelta(days=91)).isoformat()
    known = sorted(
        e["date"] for e in events
        if "실적" in e.get("title", "") and "해제" not in e.get("title", "") and symbol in [t.strip() for t in str(e.get("tickers", "")).split(",")]
        and str(e.get("date", "")) >= today.isoformat() and abs(_days_between(_quarter_before(e["date"], last), q_end)) <= 45
    )
    days = sorted({d for d in known[:1] + [day] if d and d >= yesterday})
    if sure and day:
        txt, kr = earn_kr(symbol, day)
        when = f"{txt} 발표" + (" (한국시간)" if kr else "")
    elif days:
        first, final = days[0], days[-1]
        (t0, _), (t1, kr) = earn_kr(symbol, first), earn_kr(symbol, final)
        when = f"{t1} 무렵" if _days_between(first, final) <= 1 else f"{t0}–{t1.replace('미국 ', '')} 사이"
        when += " (한국시간, 미확정)" if kr else " (미확정)"
    else:
        when = "발표일 미정" if base or symbol in EARN_BASE else ""
    ago = next((r for r in data["rows"] if abs(_days_between(r["end"], q_end) - 365) <= 20), {})
    past = [(p["act"] - p["est"]) / abs(p["est"]) * 100.0 for p in live["past"]] if live and live["past"] else list((base or {}).get("past", ()))
    if eps[0] is None and not rev[0] and not guide and not when:
        return None
    return {"symbol": symbol, "when": when, "eps": eps, "rev": rev, "growth": _growth(rev[0], ago.get("rev")), "asof": asof, "guide": guide, "past": past,
            "weeks": (base or {}).get("weeks", 13), "beats": guide_beats(symbol, data["rows"]),
            "follows": abs(_days_between(last, q_end) - 91) <= 20}  # 표에 있는 마지막 분기가 바로 앞 분기인지


def long_quarter(rep: dict) -> str:
    return "" if rep["weeks"] == 13 else f", {rep['weeks']}주 분기"


def report_line(rep: dict | None) -> str:
    """한 줄 요약: 발표 예상일 · 예상 매출 · 예상 EPS"""
    if not rep:
        return ""
    parts = [f"다음 실적 {rep['when']}" if rep["when"] else "다음 실적"]
    if rep["rev"][0]:
        parts.append(f"예상 매출 {usd_kr(rep['rev'][0])}" + (f" ({_pct_kr(rep['growth'])}{long_quarter(rep)})" if rep["growth"] is not None else ""))
    if rep["eps"][0] is not None:
        parts.append(f"예상 EPS {usd_eps(rep['eps'][0])}")
    return "📅 " + " · ".join(parts)


def report_card_html(rep: dict, data: dict) -> str:
    cells, lines = [], []
    rev, eps, guide, beats = rep["rev"], rep["eps"], rep["guide"], rep["beats"]
    steady = len(beats) >= 2 and min(beats) > 0  # 늘 가이던스를 넘겨 온 회사
    if rev[0]:
        g_now = _growth(data["rows"][0]["rev"], (_year_ago(data["rows"], 0) or {}).get("rev"))
        cells.append({"icon": "📈", "title": "시장 예상 매출", "value": usd_kr(rev[0]), "light": "",
                      "sub": (_vs_year_ago(rep["growth"]) + (f" (지난 분기엔 {_pct_kr(g_now)})" if g_now is not None and rep["follows"] else "")) if rep["growth"] is not None else "1년 전 분기 자료 없음"})
    if eps[0] is not None:
        cells.append({"icon": "💲", "title": "시장 예상 EPS", "value": usd_eps(eps[0]), "light": "", "sub": f"예상 범위 {usd_eps(eps[1])}–{usd_eps(eps[2])}" if eps[1] is not None and eps[2] is not None else ""})
    if guide and guide["rev"]:
        lo, hi = guide["rev"]
        cells.append({"icon": "🏢", "title": "회사 가이던스 (매출)", "value": usd_range(lo, hi), "light": "", "sub": f"{earn_kr(rep['symbol'], guide['day'])[0]} 발표"})
        mid = (lo + hi) / 2
        if rev[0]:
            place = "상단보다 높음" if rev[0] > hi else ("하단보다 낮음" if rev[0] < lo else "범위 안")
            cells.append({"icon": "👀", "title": "시장 눈높이", "value": f"{(rev[0] / mid - 1) * 100:+.1f}%", "light": "", "sub": f"가이던스 중간값 대비 · {f'평소엔 {min(beats):.0f}–{max(beats):.0f}% 넘김' if steady else place}"})
        if rep["weeks"] != 13:
            fit, last = 13 / rep["weeks"], data["rows"][0]["rev"]
            both = [(f"가이던스 중간값은 지난 분기보다 {_pct_kr(_growth(mid * fit, last))}", _pct_kr(_growth(mid, last)))]
            if rep["growth"] is not None:
                both.insert(0, (f"시장 예상은 1년 전보다 {_pct_kr((1 + rep['growth'] / 100) * fit * 100 - 100)}", _pct_kr(rep["growth"])))
            lines.append(f"⏱️ 이번 분기는 {rep['weeks']}주라 보통(13주)보다 깁니다. 13주로 맞추면 {', '.join(t for t, _ in both)}입니다 (그대로 보면 {', '.join(t for _, t in both)}).")
        if steady:
            bar = [mid * (1 + b / 100) for b in (min(beats), max(beats))]
            lines.append(
                f"📏 최근 {len(beats)}번 모두 가이던스 중간값을 {min(beats):.1f}–{max(beats):.1f}% 넘겼습니다. 이번에도 그만큼 넘기면 매출은 {usd_range(*bar)}입니다."
                + (" 시장 예상만 겨우 맞추면 평소보다 약한 결과입니다." if rev[0] and rev[0] < bar[0] else "")
            )
        elif beats and rep["follows"]:
            lines.append(f"📏 지난 분기 실제 매출은 가이던스 중간값보다 {abs(beats[-1]):.1f}% {'높았습니다' if beats[-1] >= 0 else '낮았습니다'}.")
    lines += [f"🏢 {m}" for m in (guide or {}).get("more", [])]
    if guide and guide.get("auto") and not guide["rev"]:
        lines.append(f"🏢 {earn_kr(rep['symbol'], guide['day'])[0]} 발표문에서 다음 분기 매출 전망을 찾지 못했습니다. 전망을 내지 않거나 전화 회의에서만 밝히는 회사일 수 있습니다.")
    if rep["past"]:
        n_up = sum(p >= 0 for p in rep["past"])
        wild = " 투자 평가손익이 섞인 숫자라 들쭉날쭉합니다." if rep["symbol"] in ("GOOGL", "GOOG", "AMZN", "META") else ""
        lines.append(f"🎯 최근 {len(rep['past'])}번 중 {n_up}번 EPS 예상을 넘음 (가장 최근 {rep['past'][-1]:+.1f}%).{wild}")
    foot = " · ".join(t for t in ((f"시장 예상은 야후가 모은 증권사 평균 ({rep['asof']})" if cells and rep["asof"] else ""), ("" if not guide or not guide["day"] or (guide.get("auto") and not guide["rev"]) else ("가이던스는 SEC 발표문에서 자동으로 읽은 값이라 링크에서 확인 필요" if guide.get("auto") else "가이던스는 회사 발표문"))) if t)
    link = "" if guide and not guide["day"] else (guide or {}).get("src") or SEC_LIST_URL.format(urllib.parse.quote(rep["symbol"]))
    link_name = "회사 발표문 열기 (영어)" if (guide or {}).get("src") else "SEC에서 실적 발표문 찾기 (영어)"
    return (
        f'<div class="stock-card"><div class="stock-card-head"><div style="font-size:15px; font-weight:800;">📅 다음 실적</div>'
        f'<div style="font-size:13px; font-weight:700;">{html.escape(rep["when"])}</div></div>'
        + (earnings_cells_html({"checks": cells}) if cells else '<div style="font-size:13px; color:#cbd5e1;">시장 예상치를 아직 받지 못했습니다.</div>')
        + "".join(f'<div style="font-size:12.5px; color:#cbd5e1; margin-top:6px; line-height:1.5;">{html.escape(t)}</div>' for t in lines)
        + (f'<div style="font-size:12px; margin-top:6px;"><a href="{html.escape(link)}" target="_blank" rel="noopener" style="color:#93c5fd;">🔗 {link_name}</a></div>' if link else "")
        + (f'<div style="font-size:11px; color:#94a3b8; margin-top:6px;">{html.escape(foot)}</div>' if foot else "") + "</div>"
    )


# ---------- AI 돈줄: 빅테크 투자 → 번 돈 → 빌린 돈 → 빌리는 값 ----------
def credit_now() -> dict:
    """우량채·하이일드·CCC 스프레드의 최근 값과 석 달 전 값(%). FRED 키가 있으면 12시간에 1번만 묻고, 브리핑 탭이 더 최근에 받은 값은 다시 묻지 않고 같이 쓴다."""
    store, key, brief = _market_store()["ig"], get_fred_api_key(), _fred_memory()
    memo = {s: store.setdefault(s, {}) for s in SPREAD_BASE}

    def keep(s: str, rows: list, ts: float) -> None:
        cut = (date.fromisoformat(rows[-1][0]) - timedelta(days=91)).isoformat()
        old = [v for d, v in rows if d <= cut] or [rows[0][1]]
        memo[s].update(ok=True, ts=ts, date=rows[-1][0], now=rows[-1][1] / 100.0, ago=old[-1] / 100.0)

    for s in memo:
        if brief["good"].get(s) and brief["good_at"] > memo[s].get("ts", 0.0):
            keep(s, brief["good"][s], brief["good_at"])
    due = [s for s, m in memo.items() if time.time() - m.get("ts", 0.0) > (43200 if m.get("ok") else 600)]
    if due and key and key.isascii():
        for s in due:
            memo[s]["ts"] = time.time()
        with ThreadPoolExecutor(max_workers=len(due)) as pool:
            jobs = {s: pool.submit(_fred_fetch_one, s, key) for s in due}
        for s, job in jobs.items():
            try:
                keep(s, job.result(), time.time())
            except FredError:
                memo[s]["ok"] = False
    return {s: {**{k: memo[s].get(k, v) for k, v in base.items()}, "live": "date" in memo[s]} for s, base in SPREAD_BASE.items()}


def credit_cells() -> list[dict]:
    """빌리는 값 두 칸: 빅테크가 속한 우량채, 그리고 약한 회사가 속한 하이일드·CCC (기준은 브리핑 탭과 같다)"""
    x, today = credit_now(), datetime.now(US_TZ).date()
    old = lambda s: (today - date.fromisoformat(x[s]["date"])).days > 45  # 오래된 값은 판단하지 않는다
    stamp = lambda s: f"{int(x[s]['date'][5:7])}/{int(x[s]['date'][8:10])} {'기준' if x[s]['live'] else '저장값'}"
    now, wide = x[IG]["now"], x[IG]["now"] - x[IG]["ago"]
    light = "⚪" if old(IG) else ("🔴" if now >= 1.5 or wide >= 0.4 else ("🟡" if now >= 1.2 or wide >= 0.1 else "🟢"))
    limit = {s["series"]: (s["warn"], s["danger"]) for s in FRED_CREDIT_SPECS}
    level = max(sum(x[s]["now"] * 100 >= v for v in limit[s]) for s in (HY, CCC))
    return [
        {"icon": "📉", "title": "우량채 스프레드 (빅테크 쪽)", "value": f"{now:.2f}%", "light": light, "sub": f"석 달 전 {x[IG]['ago']:.2f}% · {stamp(IG)}"},
        {"icon": "📉", "title": "하이일드 스프레드 (약한 쪽)", "value": f"{x[HY]['now']:.2f}%", "light": "⚪" if old(HY) or old(CCC) else ("🟢", "🟡", "🔴")[level],
         "sub": f"석 달 전 {x[HY]['ago']:.2f}% · CCC {x[CCC]['now']:.1f}% · {stamp(HY)}"},
    ]


def cash_cell(cash: float, debt: float, cash1: float | None, debt1: float | None, stake: float = 0.0, sure: bool = True) -> dict:
    """쌓아 둔 현금이 장기 차입금보다 얼마나 많은지. cash는 투자 지분(stake)을 뺀 값, 새 분기의 지분을 확인하지 못했으면(sure=False) 신호등을 매기지 않는다."""
    if not sure:
        return {"icon": "💰", "title": "현금 (단기투자 포함)", "value": usd_kr(cash), "light": "", "sub": "앤트로픽·스페이스X 주식이 섞였는지 확인 전이라 신호등 보류"}
    net, net1 = cash - debt, cash1 - debt1 if cash1 and debt1 else None
    light = "🔴" if net < 0 else ("🟡" if net1 is not None and net < net1 * 0.7 else "🟢")
    size, word = (lambda v: usd_kr(abs(v)).replace(" 달러", "")), (lambda v: "많음" if v >= 0 else "적음")
    return {"icon": "💰", "title": "현금 (투자 지분 제외)" if stake else "현금 (단기투자 포함)", "value": usd_kr(cash), "light": light,
            "sub": f"빌린 돈보다 {size(net)} {word(net)}" + ("" if net1 is None else f" (1년 전 {size(net1)}{'' if word(net) == word(net1) else ' ' + word(net1)})")
            + (f" · 공시 {usd_kr(cash + stake)}에서 스페이스X {usd_kr(stake)} 제외" if stake else "")}


def _load_light(load: float) -> str:
    """설비투자 ÷ 영업현금흐름(%). 2012–2025년 빅테크 4곳 합계는 69%를 넘은 적이 없다."""
    return "🔴" if load > 100 else ("🟡" if load >= 70 else "🟢")


def _debt_light(times: float) -> str:
    return "🔴" if times >= 1.5 else ("🟡" if times >= 1.2 else "🟢")


def ai_money_chain() -> dict | None:
    """빅테크 4곳 합계: 투자 속도, 번 현금으로 감당되는지, 빌린 돈, 빌리는 값"""
    books = [(get_earnings(s, ask=bool(sec_mail()))[0] or {}).get("rows") for s in AI_BIG4]
    if not all(books):
        return None
    end = min(rows[0]["end"] for rows in books)  # 네 곳이 모두 발표한 가장 최근 분기

    def total(day: str, pick) -> float | None:
        vals = []
        for rows in books:
            r = next((r for r in rows if abs(_days_between(r["end"], day)) <= 12), None)
            v = pick(r) if r else None
            if v is None:
                return None
            vals.append(v)
        return sum(vals)

    back = lambda day, n: (date.fromisoformat(day) - timedelta(days=n)).isoformat()
    spend = lambda r: r["cfo"] - r["fcf"] if r["cfo"] is not None and r["fcf"] is not None else None
    cap, cap1, cap_q, cap_q1 = (total(back(end, n), spend) for n in (0, 365, 91, 456))
    cfo, cfo1 = (total(back(end, n), lambda r: r["cfo"]) for n in (0, 365))
    if not (cap and cap1 and cfo and cfo1):
        return None
    g, g_q = _growth(cap, cap1), _growth(cap_q, cap_q1)
    load, load1 = cap / cfo * 100.0, cap1 / cfo1 * 100.0
    slow = g_q is not None and g < g_q - max(5.0, abs(g_q) * 0.2)
    checks = [
        {"icon": "🏗️", "title": "빅테크 4곳 설비투자", "value": usd_kr(cap), "light": "🔴" if g < 0 else ("🟡" if slow else "🟢"), "sub": _vs_year_ago(g) + (f" (직전 분기엔 {_pct_kr(g_q)})" if g_q is not None else "")},
        {"icon": "💸", "title": "설비투자 ÷ 영업현금흐름", "value": f"{load:.0f}%", "light": _load_light(load), "sub": f"1년 전 {load1:.0f}% · 100% 넘으면 번 돈으로 모자람"},
    ]
    debt, debt1 = (total(back(end, n), lambda r: r.get("debt")) for n in (0, 365))
    # 현금에서 투자 지분(스페이스X 등)을 뺀다. 한 곳이라도 확인하지 못한 분기면 신호등과 빚 비교를 보류한다
    at = lambda day: [(s, next((r for r in rows if abs(_days_between(r["end"], day)) <= 12), {})) for s, rows in zip(AI_BIG4, books)]
    parts, parts1 = ([cash_without_stakes(s, r) for s, r in at(back(end, n))] for n in (0, 365))
    cash, cash1 = (None if any(p[0] is None for p in ps) else sum(p[0] for p in ps) for ps in (parts, parts1))
    stake, sure = sum(p[1] for p in parts), all(p[2] for p in parts + parts1)
    if debt and debt1:
        checks.append({"icon": "🏦", "title": "빌린 돈 (장기 차입금)", "value": usd_kr(debt), "light": _debt_light(debt / debt1), "sub": f"1년 전 {usd_kr(debt1)} ({debt / debt1:.1f}배)"})
        if cash:
            checks.append(cash_cell(cash, debt, cash1, debt1, stake, sure))
    checks += credit_cells()
    if g < 0:
        state, say = "🔴 투자 감소", "빅테크 투자가 1년 전보다 줄었습니다. 납품 회사 매출에 부담입니다."
    elif slow:
        state, say = "🟡 투자 둔화", "투자가 늘고는 있지만 속도가 느려졌습니다. 납품 회사 매출 증가도 느려질 수 있습니다."
    elif load > 100:
        state, say = "🟠 번 돈보다 더 쓰는 투자", "투자가 빠르게 늘어 납품 회사 매출을 받쳐 줍니다. 다만 번 돈보다 더 쓰고 있어, 투자 계획이 줄거나 빌리는 값이 뛰면 납품 회사 실적이 먼저 흔들릴 수 있습니다."
        if cash and debt and sure:
            say += (" 투자 지분을 빼도" if stake and cash >= debt else "") + " 네 곳을 합친 현금이 아직 빌린 돈보다 많아 **당장 위험하다는 뜻은 아닙니다**." if cash >= debt else " 네 곳을 합친 현금보다 빌린 돈이 많아, 투자를 이어 가려면 계속 빌려야 합니다."
            short = [EARN_BASE[s]["name"] for (s, r), p in zip(at(end), parts) if p[0] and r.get("debt") and p[0] < r["debt"]]
            if short and cash >= debt:
                say += f" 다만 {'·'.join(short)}{'은' if (ord(short[-1][-1]) - 0xAC00) % 28 else '는'} 이미 빌린 돈이 더 많습니다."
    else:
        state, say = "🟢 번 돈으로 투자 확대", "번 돈 안에서 투자를 늘리고 있어 납품 회사에 좋은 환경입니다."
    plan = AI_PLAN["text"] if datetime.now(US_TZ).date().isoformat() < AI_PLAN["until"] else ""
    lease = f"📝 빌린 돈에 안 잡히는 약속: 계약만 하고 아직 시작하지 않은 리스가 네 곳 합쳐 약 {sum(AI_LEASES.values()) / 1e6:.0f}조 달러입니다 (2026년 9월 말)." if datetime.now(US_TZ).date().isoformat() < AI_LEASE_UNTIL else ""
    foot = f"구글·아마존·메타·마이크로소프트 합계 ({end[:4]}년 {int(end[5:7])}월에 끝난 분기) · 종목 판정에는 넣지 않은 참고 자료"
    return {"state": state, "say": say, "checks": checks, "plan": plan, "lease": lease, "foot": foot}


def chain_card_html(title: str, state: str, checks: list[dict], texts: list[str], foot: str) -> str:
    return (
        f'<div class="stock-card" style="border-left:4px solid #a78bfa;"><div class="stock-card-head"><div style="font-size:15px; font-weight:800;">🔗 {html.escape(title)}</div>'
        f'<div style="font-size:12.5px; font-weight:700;">{html.escape(state)}</div></div>{earnings_cells_html({"checks": checks})}'
        + "".join(f'<div style="font-size:13px; color:#e2e8f0; margin-top:8px; line-height:1.55;">{md_bold_to_html(t)}</div>' for t in texts if t)
        + f'<div style="font-size:11px; color:#94a3b8; margin-top:6px;">{html.escape(foot)}</div></div>'
    )


def invest_payback(symbol: str, data: dict | None) -> float | None:
    """지난해 설비투자 100달러당, 그 뒤 1년 동안 늘어난 영업이익(달러). 대략적인 투자 효율"""
    rows = (data or {}).get("rows", [])[:8]
    if len(rows) < 8 or _days_between(rows[7]["end"], rows[0]["end"]) > 660 or any(r["oi"] is None for r in rows) or any(r["cfo"] is None or r["fcf"] is None for r in rows[4:]):
        return None
    once = EARN_ONEOFF.get(symbol, {})
    oi = [r["oi"] + once.get(r["end"], (0,))[0] for r in rows]
    spent = sum(r["cfo"] - r["fcf"] for r in rows[4:])
    return (sum(oi[:4]) - sum(oi[4:])) / spent * 100.0 if spent > 0 else None


def spender_facts(symbol: str, data: dict) -> tuple[list[dict], float | None]:
    """투자를 크게 하는 회사: 번 돈으로 감당되는지, 얼마나 빌렸는지, 투자가 이익이 되는지"""
    now, ago = data["rows"][0], _year_ago(data["rows"], 0) or {}
    checks = []
    if now.get("cfo") and now["cfo"] > 0 and now.get("fcf") is not None:
        load = (now["cfo"] - now["fcf"]) / now["cfo"] * 100.0
        old = f"1년 전 {(ago['cfo'] - ago['fcf']) / ago['cfo'] * 100:.0f}% · " if ago.get("cfo") and ago["cfo"] > 0 and ago.get("fcf") is not None else ""
        checks.append({"icon": "💸", "title": "설비투자 ÷ 영업현금흐름", "value": f"{load:.0f}%", "light": _load_light(load), "sub": old + "100% 넘으면 번 돈으로 모자람"})
    if now.get("debt") and ago.get("debt"):
        checks.append({"icon": "🏦", "title": "빌린 돈 (장기 차입금)", "value": usd_kr(now["debt"]), "light": _debt_light(now["debt"] / ago["debt"]), "sub": f"1년 전 {usd_kr(ago['debt'])} ({now['debt'] / ago['debt']:.1f}배)"})
        if now.get("cash"):
            (c0, stake, ok0), (c1, _, ok1) = cash_without_stakes(symbol, now), cash_without_stakes(symbol, ago)
            checks.append(cash_cell(c0, now["debt"], c1, ago["debt"], stake, ok0 and ok1))
    pay = invest_payback(symbol, data)
    if pay is not None:
        peers = [(EARN_BASE[s]["name"], invest_payback(s, get_earnings(s, ask=False)[0])) for s in AI_BIG4 if s != symbol]
        checks.append({"icon": "🌱", "title": "투자 100달러당 늘어난 이익", "value": f"{pay:.0f}달러", "light": "", "sub": " · ".join(f"{n} {p:.0f}" for n, p in peers if p is not None)})
    return checks + credit_cells()[:1 if symbol in AI_BIG4 or symbol == "GOOG" else 2] if checks else [], pay


def spender_card_html(symbol: str, data: dict) -> str:
    now = data["rows"][0]
    checks, pay = spender_facts(symbol, data)
    if not checks:
        return ""
    texts = []
    if symbol in AI_LEASES and datetime.now(US_TZ).date().isoformat() < AI_LEASE_UNTIL:
        texts.append(f"📝 빌린 돈에 안 잡히는 약속: 계약만 하고 아직 시작하지 않은 리스가 **{usd_kr(AI_LEASES[symbol])}**입니다 (2026년 9월 말).")
    if cash_without_stakes(symbol, now)[1]:
        texts.append("💰 스페이스X 주식은 당장 팔기 어려워 현금에서 뺐습니다. 가치가 없다는 뜻은 아니라서 실제 여력은 이보다 큽니다.")
    if pay is not None:
        texts.append("🌱 투자 100달러당 늘어난 이익은 지난해 설비투자와 그 뒤 1년간 늘어난 영업이익을 견준 어림값입니다. 데이터센터는 매출이 나기까지 시간이 걸리고 감가상각이 먼저 잡혀서, 지금 낮다고 실패한 투자라는 뜻은 아닙니다. 리스로 쓰는 설비는 빠져 있습니다.")
    return chain_card_html("AI 투자 부담", "", checks, texts, "종합 판정에는 넣지 않은 참고 자료입니다.")


def show_sec_guide() -> None:
    st.info(
        "🔑 **SEC 자료를 받으려면 이메일 한 줄이 필요합니다 (처음 한 번만)**\n\n"
        "SEC는 자료를 자동으로 받는 사람에게 이메일을 밝히도록 합니다. 가입이나 키 발급은 없습니다.\n\n"
        "1. [Streamlit 관리 화면](https://share.streamlit.io)에서 내 앱 옆 **⋮ → Settings → Secrets**를 엽니다.\n"
        "2. 맨 윗줄에 `sec_email = \"본인 이메일\"`을 넣고 **Save**를 누릅니다.\n"
        "3. 1분쯤 뒤 다시 검색합니다.\n\n"
        "이메일은 SEC에 접속할 때만 쓰이고 화면에는 나오지 않습니다. GitHub나 채팅방에는 올리지 마세요."
    )


def earnings_cells_html(a: dict) -> str:
    return '<div class="stock-grid">' + "".join(
        f'<div class="stock-cell"><span class="stock-cell-label">{c["icon"]} {html.escape(c["title"])}</span>'
        f'<span class="stock-cell-val">{c["light"]} {html.escape(c["value"])}</span>'
        f'<span class="stock-cell-label" style="margin:2px 0 0 0;">{html.escape(c["sub"])}</span></div>'
        for c in a["checks"]
    ) + "</div>"


def build_earnings_chart(data: dict, by_ni: bool = False):
    """위: 분기 매출 막대, 아래: 이익률 선. 비교하는 두 분기(이번, 1년 전)만 진하게 하고 숫자를 붙인다."""
    rows = []
    for r in data["rows"][::-1]:  # 공시되지 않은 분기는 붙여 그리지 않고 빈 칸으로 둔다
        while rows and _days_between(rows[-1]["end"], r["end"]) > 130:
            rows.append({"end": (date.fromisoformat(rows[-1]["end"]) + timedelta(days=91)).isoformat(), "rev": None, "oi": None, "ni": None})
        rows.append(r)
    ago = _year_ago(data["rows"], 0)
    marked = {rows[-1]["end"], ago["end"] if ago else ""}
    x = [f"{r['end'][2:4]}년<br>{int(r['end'][5:7])}월" for r in rows]
    rev = [None if r["rev"] is None else r["rev"] / 100.0 for r in rows]
    key, word = ("ni", "순이익률") if by_ni else ("oi", "영업이익률")
    rate = [r[key] / r["rev"] * 100.0 if r[key] is not None and r["rev"] else None for r in rows]
    near = lambda i: [v for v in rate[max(i - 1, 0):i] + rate[i + 1:i + 2] if v is not None]
    side = ["bottom center" if v is not None and near(i) and sum(near(i)) / len(near(i)) > v else "top center" for i, v in enumerate(rate)]  # 선에 가리지 않는 쪽
    tag = lambda vals, fmt: [fmt.format(v) if v is not None and r["end"] in marked else "" for v, r in zip(vals, rows)]
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.58, 0.42], vertical_spacing=0.16, subplot_titles=("분기 매출 (억 달러)", f"{word} (%)"))
    fig.add_trace(go.Bar(
        x=x, y=rev, text=tag(rev, "{:,.0f}" if max(v or 0 for v in rev) >= 100 else "{:,.1f}"), textposition="outside", cliponaxis=False, width=0.62,
        marker=dict(color="#3987e5", opacity=[1.0 if r["end"] in marked else 0.45 for r in rows]), hovertemplate="%{x}<br>매출 %{y:,.1f}억 달러<extra></extra>",
    ), row=1, col=1)
    fig.add_trace(go.Scatter(
        x=x, y=rate, mode="lines+markers+text", text=tag(rate, "{:.1f}%"), textposition=side, cliponaxis=False,
        line=dict(color="#d95926", width=2), marker=dict(size=[9 if r["end"] in marked else 5 for r in rows], color="#d95926"), hovertemplate="%{x}<br>" + word + " %{y:.1f}%<extra></extra>",
    ), row=2, col=1)
    fig.update_layout(height=350, margin=dict(l=8, r=8, t=30, b=8), template="plotly_dark", showlegend=False, dragmode=False)
    fig.update_xaxes(type="category", fixedrange=True, showgrid=False, tickangle=0)
    fig.update_yaxes(fixedrange=True, nticks=4, gridcolor="rgba(148,163,184,0.18)", rangemode="tozero", zerolinecolor="rgba(148,163,184,0.45)")
    good = [v for v in rate if v is not None]
    if good:  # 위아래 숫자가 잘리지 않게 여유를 둔다
        lo, hi = min(0.0, min(good)), max(0.0, max(good))
        fig.update_yaxes(range=[lo - (hi - lo) * (0.3 if lo < 0 else 0), hi + (hi - lo) * 0.32], row=2, col=1)
    top = max((v for v in rev if v is not None), default=0)
    if top > 0:
        fig.update_yaxes(range=[0, top * 1.2], row=1, col=1)
    return fig


def _yahoo_day(v) -> str:
    """야후 날짜 값({"raw": 초, "fmt": "2026-09-30"} 또는 초)을 '2026-09-30' 꼴로 바꾼다. 모르는 모양이면 빈 글자."""
    try:
        return date.fromisoformat(str(v["fmt"])).isoformat()
    except (TypeError, KeyError, ValueError):
        pass
    raw = v.get("raw") if isinstance(v, dict) else v
    try:
        return datetime.fromtimestamp(raw, timezone.utc).date().isoformat() if raw and raw > 0 else ""
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _yahoo_slot(e: dict, day: str) -> str:
    """야후가 확정 발표 시각을 줄 때만 'after'(장 마감 뒤) 또는 'before'(개장 전). 예상일의 시각은 임시값일 수 있어 쓰지 않는다."""
    v = (e.get("earningsDate") or [None])[0]
    raw = v.get("raw") if isinstance(v, dict) else v
    if e.get("isEarningsDateEstimate") is not False or not isinstance(raw, (int, float)) or raw <= 0 or raw % 86400 == 0:
        return ""
    t = datetime.fromtimestamp(raw, US_TZ)
    if t.date().isoformat() != day:
        return ""
    return "after" if t.hour >= 16 else "before" if (t.hour, t.minute) < (9, 30) else ""


def fetch_estimates(symbol: str, wait: float = 43200) -> dict | None:
    """야후의 시장 예상치. wait초(보통 12시간)에 1번만 묻고, 실패하면 전에 받은 값을 그대로 둔다. ts = 값을 받은 시각, tried = 마지막으로 물은 시각."""
    book = _market_store()["est"]
    hit = book.get(symbol)
    if hit and time.time() - hit["tried"] < (wait if hit["why"] == "ok" else 600):
        return hit
    if _resting("yahoo_opt") or _resting("yahoo_est"):
        return hit
    data, why = None, "empty"
    num = lambda v: float(v["raw"]) if isinstance(v, dict) and v.get("raw") is not None else (float(v) if isinstance(v, (int, float)) else None)
    try:
        _count("yahoo")
        raw = yf.Ticker(symbol)._data.get_raw_json(
            f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{symbol}",
            params={"modules": "earningsHistory,calendarEvents", "corsDomain": "finance.yahoo.com", "formatted": "false", "symbol": symbol},
        )
        res = raw["quoteSummary"]["result"][0]
        past = [
            {"q": _yahoo_day(h.get("quarter")), "act": num(h.get("epsActual")), "est": num(h.get("epsEstimate"))}
            for h in (res.get("earningsHistory") or {}).get("history") or []
        ]
        e = (res.get("calendarEvents") or {}).get("earnings") or {}
        days = [d for d in map(_yahoo_day, e.get("earningsDate") or []) if d]
        data = {"past": [p for p in past if p["act"] is not None and p["est"]], "date": days[0] if days else "", "sure": e.get("isEarningsDateEstimate") is False, "slot": _yahoo_slot(e, days[0]) if days else "",
                "eps": num(e.get("earningsAverage")), "eps_lo": num(e.get("earningsLow")), "eps_hi": num(e.get("earningsHigh")),
                "rev": num(e.get("revenueAverage")), "rev_lo": num(e.get("revenueLow")), "rev_hi": num(e.get("revenueHigh"))}
        if data["past"] or data["eps"] is not None:
            why = "ok"
        else:
            data = None
    except Exception as ex:
        data, why = None, "blocked" if _is_rate_limit_err(ex) else "error"
        if why == "blocked":
            _rest("yahoo_est", 600)
    now = time.time()
    book[symbol] = {"ts": now, "tried": now, "data": data, "why": why} if data else {"ts": (hit or {}).get("ts", 0.0), "tried": now, "data": (hit or {}).get("data"), "why": why}
    return book[symbol]


# ==================== AI에게 물어볼 글 (앱 숫자가 채워진 질문) ====================
ASK_TERMS = ("1–2주 (단기)", "몇 달 (중기)", "1년 이상 (장기)")
ASK_HOLDS = ("아직 안 샀음", "이미 갖고 있음")
LEVERAGED = {"TQQQ", "SQQQ", "QLD", "QID", "SSO", "SDS", "UPRO", "SPXL", "SPXS", "SPXU", "UDOW", "SDOW", "TNA", "TZA", "SOXL", "SOXS", "TECL", "TECS", "FNGU", "FNGD",
             "BULZ", "LABU", "LABD", "NVDL", "NVDX", "NVDU", "NVDD", "TSLL", "TSLQ", "TSLZ", "AMZU", "GGLL", "METU", "PTIR", "PLTU", "CONL", "MSTU", "MSTX", "YINN", "UVXY"}


# 과거 시험 결과 (개별주 12개: 잘된 5개와 부진한 7개, 2010–2026년, 1년 뒤). AI가 계획을 말할 때 근거로 쓰게 한다. 검토가는 주가 변동성으로 대신 계산했고 수수료·세금은 뺐다.
ASK_RECORD = ("개별주 12개를 2010–2026년에 1년씩 시험 (평균 / 결과가 나쁜 10%의 경계): 한 번에 사서 보유 +26% / -29% · 검토가에서 3번 나눠 사기 +21% / -25% · "
              "나눠 사되 200일선 아래면 추가 매수 쉬기 +19% / -18% · 검토가마다 나눠 사고팔기 +8% / -13%")


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("**", "")).strip()


def ask_price_lines(symbol: str, spot: float, chg: float | None, px: dict | None, short_r: dict, long_r: dict) -> list[str]:
    """화면에 보이는 주가·옵션 숫자를 글로."""
    s50 = (px or {}).get("sma50")
    risk, index = month_risk(symbol, short_r, long_r), symbol in INDEX_ETFS
    judge = f"앱 판정: {status_of(spot, short_r, None)}"
    if risk is not None:
        judge += f" · 한 달 안에 10% 넘게 빠진 과거 비율 100번 중 약 {risk}번 (" + ("200일선 위치가 이랬던 지수" if index else f"옵션 변동성이 {month_iv(short_r, long_r):.0f}%쯤이던 개별주") + f" 기록, 평소 {RISK_USUAL[index]}번)"
    out = [f"기준: 주가는 {(px or {}).get('last_date', '')} 정규장(시간외 미반영), 옵션은 {option_source_text(long_r)}",
           f"주가 ${spot:,.2f} ({fmt_chg(chg)}) · " + ("200일선 대비 " if ma200_gap(px) is not None else "") + ma200_text(px) + (f" · 50일선 대비 {(spot / s50 - 1) * 100:+.1f}%" if s50 else ""),
           judge]
    rough = " (옵션을 못 받아 주가 변동성으로 어림한 값)" if long_r.get("opt_state") == "hv_fallback" else ""
    for name, r in (("단기", short_r), ("중장기", long_r)):
        out.append(f"{name} {until_text(r)}{rough}: 옵션이 예상하는 범위 {range_text(r)}")
    if not rough:
        hv = (px or {}).get("hv20")
        out.append(f"옵션 변동성 {long_r['atm_iv']:.0f}%{'(추정)' if long_r.get('iv_est') else '(옵션 가격으로 직접 계산)' if long_r.get('iv_how') else ''}" + (f" · 최근 20일 실제 변동성 {hv:.0f}%" if hv else "")
                   + (" (과거 이렇게 벌어졌던 때, 다음 20거래일의 실제 변동성은 옵션 쪽에 가까웠음)" if hv and hv >= long_r["atm_iv"] * 1.4 and not long_r.get("iv_est") else "")
                   + (" · 옵션 거래가 얇아 예상 범위와 검토가의 신뢰도가 낮음" if short_r.get("low_liquidity") else ""))
    for side, word in (("buy", "매수"), ("sell", "매도")):
        got = [(n, review_view(symbol, r, spot, side, k)) for n, r, k in (("단기", short_r, "s"), ("중장기", long_r, "l"))]
        got = [f"{n} {v['price']} ({v['gap']}, {v['odds']})" for n, v in got if v]
        if got:
            out.append(f"{word} 검토가: {' · '.join(got)}")
    return out


def ask_earning_lines(symbol: str, events: list[dict]) -> list[str]:
    """실적 탭의 숫자를 글로. 저장값이 없는 종목은 SEC에 묻는다 (이메일을 넣어 둔 경우, 하루 1번)."""
    if symbol in EARN_ETFS or symbol in LEVERAGED:
        return []
    data = get_earnings(symbol, ask=bool(sec_mail()))[0]
    if not data:
        return ["실적: 앱에 자료가 없음. 최근 분기 실적과 다음 실적 예상치를 웹에서 찾아 줘"]
    a = analyze_earnings(data, symbol)
    out = [f"실적 {quarter_kr(a['now'])}: " + " / ".join(f"{c['title']} {c['value']}, {c['sub']}" for c in a["checks"]) + f" → 앱 판정 {a['verdict']}"]
    if earnings_age(data) > EARN_STALE_DAYS:
        out.append(f"이 숫자는 {earnings_age(data)}일 전에 끝난 분기야. 더 새 실적이 나왔는지 웹에서 먼저 확인해 줘")
    out += [_plain(t) for t in a["warn"][:3] + a["notes"][:2]]
    out += [f"{t} (지분 제외는 추정치)" for t in [core_line(symbol, data)] if t]
    out += [f"남은 현금 {name}: {usd_kr(v0)}" + (f", 1년 전 {usd_kr(v1)}" if v1 is not None else "") for name, _, v0, v1 in fcf_views(data)[1:]]
    rep = next_report(symbol, data, events, ask=False)
    if rep:
        line = report_line(rep).replace("📅 ", "")
        guide, beats = rep["guide"], rep["beats"]
        if guide and guide["rev"]:
            line += f" · 회사 가이던스 매출 {usd_range(*guide['rev'])}"
        if len(beats) >= 2:
            line += f" · 최근 {len(beats)}번 실제 매출은 가이던스 중간값보다 " + (f"{min(beats):.1f}–{max(beats):.1f}% 높았음" if min(beats) > 0 else f"{min(beats):+.1f}%에서 {max(beats):+.1f}% 사이")
        out.append(line)
        out += [_plain(t) for t in (guide or {}).get("more", [])]
    if symbol in AI_SUPPLIERS:
        chain = ai_money_chain()
        out += [_plain("고객: " + AI_SUPPLIERS[symbol])] if AI_SUPPLIERS[symbol] else []
        out += [f"빅테크 4곳의 투자({chain['state']}): " + " / ".join(f"{c['title']} {c['value']}, {c['sub']}" for c in chain["checks"])] if chain else []
    elif symbol in AI_SPENDERS:
        checks, _ = spender_facts(symbol, data)
        out += ["AI 투자 부담: " + " / ".join(f"{c['title']} {c['value']}, {c['sub']}" for c in checks)] if checks else []
        out += [f"현금 설비투자 {name}까지 더한 값: {usd_kr(v0)}" + (f", 1년 전 {usd_kr(v1)}" if v1 is not None else "") for name, _, v0, v1 in capex_views(data)[1:]]
        out += [f"아직 시작하지 않은 리스 약속 {usd_kr(AI_LEASES[symbol])} (2026년 9월 말, 빌린 돈에는 안 잡힘)"] if symbol in AI_LEASES and datetime.now(US_TZ).date().isoformat() < AI_LEASE_UNTIL else []
    return out


def ask_market_lines(price_map: dict, macros: list[dict], credits: list[dict], q_alarm: tuple) -> list[str]:
    """브리핑 탭 맨 위 종합 분석과 거시 숫자를 글로 (뉴스는 AI가 찾게 둔다)."""
    spx = next((x for x in parse_specs_from_batch(price_map, INDEX_SPECS[:1]) if x.get("ok")), None)
    out = []
    if spx:
        v = combine_view(spx, q_alarm, credits, {})
        out += [f"앱 종합 분석(S&P 500 기준): {v['head']}. {v['body'].replace('주가', '지수')}", f"신용: {v['credit']}"]
    got = [f"{m['label']} {m['val_str']}" for m in macros if m.get("ok")]
    return out + (["거시: " + " · ".join(got)] if got else [])


def ask_event_lines(symbol: str, rows: list[dict]) -> list[str]:
    """30일 안 일정: 이 종목 일정은 모두, 시장 전체 일정은 중요도가 가장 높은 것만."""
    tags = lambda r: [t.strip() for t in str(r["tickers"]).split(",")]
    near = [r for r in rows if 0 <= r["diff"] <= 30 and (symbol in tags(r) or (r["imp"].startswith("🔴") and (r["cat"] == "금리·물가" or "전 종목" in tags(r))))]
    return [f"{int(r['date'][5:7])}/{int(r['date'][8:10])} " + re.sub(r"^\[[^\]]*\]\s*", "", r["title"]) for r in near[:10]]


def build_ai_question(symbol: str, name: str, px: dict | None, term: str, hold: str, facts: list[tuple[str, list[str]]]) -> str:
    """질문은 겹치지 않게 8개, 규칙은 AI가 숫자를 지어내지 못하게 하는 데 쓴다."""
    fund, gap, days = symbol in EARN_ETFS or symbol in LEVERAGED, ma200_gap(px), (px or {}).get("bars", 0)
    rules = [
        "숫자는 [자료]에 있는 것을 그대로 쓰고, 없는 숫자는 웹에서 찾아 출처와 날짜를 붙여 줘. 못 찾으면 \"확인 불가\"라고 써 줘. 기관 보유나 공매도처럼 늦게 나오는 자료는 기준 날짜를 꼭 써 줘.",
        "[자료]의 기준 시각 뒤에 나온 큰 뉴스나 주가 변화가 있으면 맨 먼저 알려 줘.",
        "검토가는 지정가를 걸 자리일 뿐 지지선이나 저항선이 아니야. 판정·급락 비율·검토가는 앱이 어림한 참고값이라, 틀렸다고 보면 이유를 대고 반박해 줘.",
        "확률(%)은 과거 빈도처럼 근거가 있을 때만 쓰고, 없으면 높음·보통·낮음으로 써 줘.",
        "\"지금은 사지 않는다\"도 답이야. 억지로 매수 구간을 만들지 마.",
    ]
    if gap is not None and gap < 0 and not fund:
        rules.append("200일선 아래인 개별주라 추가 매수는 쉬는 쪽을 기본으로 두고, 사자면 그 이유를 대 줘.")
    if gap is None and 0 < days < 200:
        rules.append(f"상장한 지 {days}거래일이라 200일선이나 5년 평균이 없어. 없는 항목은 건너뛰어 줘.")
    if symbol in LEVERAGED:
        rules.append("레버리지 상품이라 오래 들수록 깎이는 효과와 보유 기간의 한계를 따로 적어 줘.")
    rules.append("휴대폰으로 읽을 거라 쉬운 말로 2,000자 안팎, 표는 3칸까지만 써 줘.")
    asks = [
        "한 줄 결론과, 그 결론이 틀렸다고 볼 조건",
        "지금 가격을 실제로 움직이는 이유 1–2개",
        "구성: 많이 담긴 종목과 쏠림, 그 종목들이 요즘 어떤지" if fund else "사업: 매출·이익률·남는 현금이 좋아지는지, 가장 약한 고리는 무엇인지",
        "가격: 담긴 종목들의 선행 PER이 과거 평균보다 비싼지" if fund else "가격: 선행 PER을 과거 평균과 경쟁사 2곳에 견주고, 다음 실적에서 넘어야 할 숫자",
        "오를 이유 3개와 내릴 이유 3개를 같은 무게로, 그리고 방향을 가를 변수 3개",
        "계획: 계속 들고 갈지, 일부만 판다면 어느 가격인지, 더 사지 말아야 할 조건은 무엇인지" if hold == ASK_HOLDS[1] else "계획: 산다면 나눠 살 가격(최대 3곳)과 멈출 조건, 기다린다면 무엇을 보고 들어갈지",
        "[자료]의 숫자와 요즘 뉴스가 서로 어긋나는 곳",
        "끝으로 네 결론을 스스로 반박해 줘",
    ]
    lines = [f"미국 {'ETF' if fund else '주식'} {symbol}{f'({name})' if name else ''} {'상품' if fund else '종목'}을 검토해 줘. [자료]는 내 웹앱이 계산한 값이야.", "", "[지킬 것]", *[f"{n}. {t}" for n, t in enumerate(rules, 1)], "", "[물어볼 것]", *[f"{n}. {t}" for n, t in enumerate(asks, 1)], "", "[자료]"]
    for title, rows in facts:
        lines += [f"■ {title}", *[f"- {t}" for t in rows]] if rows else []
    return "\n".join(lines + ["", f"[내 조건] 투자 기간 {term} · {hold}"])


# ==================== 메인 앱 시작 ====================
inject_custom_css()

watch_tickers = get_active_watchlist()

for k, v in [
    ("active_ticker", watch_tickers[0] if watch_tickers else "NVDA"),
    ("ticker_input", watch_tickers[0] if watch_tickers else "NVDA"),
    ("force_price", False),
    ("do_scan", False),
    ("scan_note", ""),
    ("force_search_ticker", False),
]:
    if k not in st.session_state:
        st.session_state[k] = v


h1, h2 = st.columns([4, 1])
h1.title("🗺️ 미국주식 쉬운 가격 지도")
if h2.button("🔄 주가·지표 새로고침", use_container_width=True):
    st.cache_data.clear()
    _fred_memory()["fail_code"] = ""
    st.session_state.force_price = True
    st.rerun()

MENU_ITEMS = ["📰 브리핑", "🗺️ 관심종목", "🔍 종목검색", "📊 실적", "📅 주요일정"]
if hasattr(st, "segmented_control"):
    menu = st.segmented_control("메뉴", MENU_ITEMS, default="📰 브리핑", label_visibility="collapsed")
    if not menu:
        menu = "📰 브리핑"
else:
    menu = st.selectbox("메뉴 이동", MENU_ITEMS, label_visibility="collapsed")

if menu == "📰 브리핑":  # 다른 탭은 쓰는 법 바로 밑에 그 탭의 내용이 나오게 한다
    st.markdown(
        '<div class="top-notice">ℹ️ 이 앱은 <b>사라·팔라를 정해 주지 않습니다.</b> '
        '예상 범위는 "이만큼 흔들릴 수 있다"는 폭이지, 지지선·저항선이 아닙니다.</div>',
        unsafe_allow_html=True,
    )

with st.expander("📌 이 앱 쓰는 법 (처음이면 한 번 읽어 주세요)", expanded=False):
    st.markdown(
        """
        이 앱은 **앞날을 맞히지 않습니다.** 지금 시장과 종목이 **얼마나 거친지** 재는 도구입니다. 사고팔지는 계획과 실적으로 정하세요.

        **살 때 (순서대로)**
        1. **이유:** 📊 실적 탭과 🔍 종목검색의 'AI에게 물어볼 글'로 사업부터 확인합니다. 이유가 없으면 앱 숫자가 좋아도 사지 않습니다.
        2. **금액:** 예상 범위가 넓을수록, 🔧 자세히 보기의 🎲 '한 달 안에 10% 넘게 빠진 적'이 높을수록 적게 삽니다. 그 일이 실제로 일어나도 견딜 만큼만 삽니다.
        3. **속도:** 📰 브리핑 색이 🟢이면 계획대로, 🟡이면 금액을 줄이고, 🔴이면 현금을 남깁니다. 종목이 200일선 아래면(매수 칸이 흐림) 추가 매수를 쉽니다.
        4. **가격:** 🔧 자세히 보기의 🛒 매수 검토가에 지정가를 걸어 둡니다. 닿지 않으면 사지 않아도 괜찮습니다.
        5. **날짜:** 범위에 📢 실적 포함이나 🔓 락업 해제 포함 표시가 있으면, 그 기간에 크게 흔들릴 일정이 있다는 뜻입니다. 그 직전에는 한꺼번에 사지 않습니다 (시험한 규칙은 아니고 상식입니다).

        **팔 때:** 앱 숫자로 팔지 않습니다. 정해 둔 비중을 넘었거나 사는 이유가 깨졌을 때만 일부를 팝니다. 팔기로 정했다면 절반은 바로, 절반은 🔧 자세히 보기의 💰 매도 검토가에 겁니다. 과거 관심 종목에서 매도 검토가에 걸고 한 달 안에 안 닿으면 판 쪽은, 바로 판 것보다 평균 0.7–1% 비싸게 팔렸고 10번 중 7번은 더 비쌌습니다. 다만 안 닿은 때는 그사이 평균 6% 떨어져 있었습니다. 들고 있었다면 개별주는 그 뒤로도 평균 8–9% 더 올랐습니다.

        **꼭 기억할 것**
        - 모든 숫자는 2010–2026년 기록입니다. 최근 몇 년은 과거보다 급락이 더 잦았습니다.
        - 앱은 종목을 하나씩 따로 잽니다. 같은 흐름(예: AI)에 묶인 종목은 한꺼번에 빠질 수 있으니, 종목 수보다 쏠림을 보세요.
        - 실적 발표, CEO 교체, 규제 같은 돌발 사건은 어떤 숫자에도 미리 나오지 않습니다.
        - 투자 판단과 책임은 본인에게 있습니다.
        """
    )

cal_dated, cal_undated, cal_source_label = load_calendar_events()
cal_rows = get_calendar_rows(cal_dated)
now_kst_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
HOLIDAY_VIEW = holiday_view()
NEWS_ONLY = menu == "📰 브리핑" and HOLIDAY_VIEW and not st.session_state.get("holiday_show_last", False)

if menu not in ("📅 주요일정", "📊 실적"):
    price_map = fetch_all_market_prices(tuple(watch_tickers), force=bool(st.session_state.force_price))
    st.session_state.force_price = False
    macro_data = parse_macro_from_batch(price_map)
    credit_data, credit_hist_df, fred_info = fetch_fred_credit_spreads()
    all_risk_indicators = macro_data + credit_data

    spx_p = price_map.get("^GSPC") or price_map.get("SPY")
    us10y_item = next((m for m in macro_data if m["key"] == "US10Y" and m.get("ok")), None)
    credit_diag = analyze_credit_spreads(
        credit_data,
        spx_chg=spx_p["chg_pct"] if isinstance(spx_p, dict) else None,
        us10y_val=us10y_item["val"] if us10y_item else None,
        us10y_chg=us10y_item["chg_pct"] if us10y_item else None,
        fred_why=fred_info["why"],
    )

    adopt_snapshot(list(dict.fromkeys(["QQQ"] + watch_tickers)))
    core_data = build_watchlist_data(watch_tickers, price_map)
    fetched_kst = price_map.get("_meta", {}).get("fetched_kst", now_kst_str)

    no_price = [sym for sym in watch_tickers if sym not in core_data or not core_data[sym][3].get("price_live", True)]
    got_dates = [price_map[sym]["last_date"] for sym in ["QQQ"] + watch_tickers if isinstance(price_map.get(sym), dict)]
    price_date = got_dates[0] if got_dates else ""
    if len(no_price) == len(watch_tickers):
        price_line = '<span class="meta-badge-bad">⛔ 야후 주가 조회 실패 — 아래 가격은 저장값이라 판단에 쓰지 마세요</span> &nbsp;|&nbsp; '
    else:
        price_line = f'📅 <b>정규장 주가:</b> {html.escape(price_date)} (시간외 미반영 · Yahoo 15분 지연) &nbsp;|&nbsp; '
        if no_price:
            price_line += f'<span class="meta-badge-bad">⛔ 미수신: {", ".join(no_price)}</span> &nbsp;|&nbsp; '
        if any(price_map[sym].get("src") == "alpaca" for sym in watch_tickers if sym in price_map):
            price_line += '<span class="meta-badge-warn">🔁 야후가 시세까지 막아 Alpaca에서 받은 값</span> &nbsp;|&nbsp; '
        if price_map["_meta"].get("late"):
            price_line += f'<span class="meta-badge-warn">⚠️ 야후 시세가 막혀 {html.escape(fetched_kst[11:16])}에 받은 값</span> &nbsp;|&nbsp; '

    by_state = {
        k: [sym for sym in watch_tickers if sym in core_data and core_data[sym][3].get("opt_state", "live") == k]
        for k in ("live", "occ", "prev", "saved", "hv_fallback")
    }
    n_total = len(watch_tickers)
    n_ok = len(by_state["live"]) + len(by_state["occ"])
    ok_times = sorted(core_data[sym][3].get("scan_time", "") for sym in by_state["live"] + by_state["occ"])
    scanned_t = ok_times[0] if ok_times else ""
    not_live = by_state["prev"] + by_state["saved"] + by_state["hv_fallback"]
    saved_age = max((datetime.now(KST).date() - datetime.strptime(BASELINE_DATE, "%Y-%m-%d").date()).days, 0)
    saved_expired = saved_age > BASELINE_EXPIRE_DAYS
    saved_txt = f"{BASELINE_DATE} 저장값 ({saved_age}일 지남{' · 만료' if saved_expired else ''})"

    old_parts = []
    for state, state_name in (("prev", "이전 스캔값"), ("saved", f"저장값({saved_age}일 지남)"), ("hv_fallback", "HV20 추정")):
        if by_state[state]:
            who = f"{n_total}종목 모두" if len(by_state[state]) == n_total else ", ".join(by_state[state])
            old_parts.append(f"{state_name}: {who}")
    old_txt = " · ".join(old_parts)
    occ_txt = ""
    if by_state["occ"]:
        occ_txt = " · 야후가 막혀 OCC로 전환" + ("" if len(by_state["occ"]) == n_total else f": {', '.join(by_state['occ'])}")

    guessed = [sym for sym in by_state["live"] if core_data[sym][3].get("iv_est")]
    if guessed:
        occ_txt += f" · 변동성은 추정: {', '.join(guessed)}"

    next_ts, next_name = next_data_change()
    next_txt = f"다음 {kst_text(next_ts, '%m/%d %H:%M')} {next_name}" if next_ts else ""

    if n_ok == n_total:
        opt_badge_html = f'<span class="{"meta-badge-warn" if guessed else "meta-badge-ok"}">{"⚠️" if guessed else "✅"} 옵션: {scanned_t} 업데이트 ({n_ok}/{n_total}종목){occ_txt} · {next_txt}</span>'
        opt_source_str = f"{scanned_t} 업데이트{occ_txt}"
    elif n_ok > 0:
        opt_badge_html = f'<span class="meta-badge-warn">⚠️ 옵션: 일부만 업데이트 ({scanned_t} · {n_ok}/{n_total}종목){occ_txt} · {old_txt}</span>'
        opt_source_str = f"일부만 업데이트 ({scanned_t} · {n_ok}/{n_total}종목){occ_txt} · {old_txt}"
    else:
        bcls = "meta-badge-bad" if (saved_expired and by_state["saved"]) else "meta-badge-warn"
        opt_badge_html = f'<span class="{bcls}">⚠️ 옵션: {old_txt or saved_txt}</span>'
        opt_source_str = old_txt or saved_txt

    status_html = f'<div class="meta-strip">{price_line}⏱️ <b>조회:</b> {html.escape(fetched_kst)}<br>{opt_badge_html}</div>'
    # 관심종목·종목검색에서는 문제가 있을 때만 상태를 보여 준다 (종목검색은 검색창 아래에)
    status_bad = "meta-badge-bad" in status_html or "meta-badge-warn" in status_html or bool(by_state["occ"])
    if (menu == "📰 브리핑" and not NEWS_ONLY) or (menu == "🗺️ 관심종목" and status_bad):
        st.markdown(status_html, unsafe_allow_html=True)
    update_slot = st.empty()

    q_spot, q_chg, _, q_s, q_l = core_data["QQQ"]
    q_al = q_s["alert_line"] or q_l["alert_line"]
    q_al_lbl = f"${q_al:,.1f}" if q_al is not None else "미산출"
    q_live = q_s.get("price_live", True)
    q_st = status_of(q_spot, q_s, q_al)
    q_cush_txt = format_alert_cushion(q_spot, q_al)[0] if q_live else "현재가 확인 못함"

    top_nums = " · ".join(f"{name} {m['val_str']}" for key, name in (("US10Y", "10년"), ("VIX", "VIX"), ("BRENT", "브렌트"), ("WTI", "WTI")) for m in macro_data if m["key"] == key and m.get("ok"))

    q_side = trend_side(q_s.get("gap200")) if q_live else ""
    if q_side == "down":
        sig_bg = "rgba(239,68,68,0.18); border:1px solid #ef4444;"
    elif not q_side:
        sig_bg = "rgba(148,163,184,0.18); border:1px solid #94a3b8;"
    elif q_side == "mid" or (q_al is not None and q_spot < q_al):
        sig_bg = "rgba(245,158,11,0.16); border:1px solid #f59e0b;"
    else:
        sig_bg = "rgba(34,197,94,0.15); border:1px solid #22c55e;"
    q_price_txt = f"<b>${q_spot:,.2f}</b> ({fmt_chg(q_chg)})" if q_live else f"{html.escape(q_s['price_note'])} ${q_spot:,.2f}"
    if menu == "📰 브리핑" and not NEWS_ONLY:
        st.markdown(
            f'<div class="top-signal-bar" style="background:{sig_bg}">'
            f'<b>나스닥(QQQ) {q_st}</b> · {q_price_txt} &nbsp;|&nbsp; '
            f'{html.escape(top_nums) or "거시 숫자 확인 못함"}'
            f'</div>',
            unsafe_allow_html=True,
        )

        with st.expander("🚦 거시 · 신용(HY·Single-B·CCC) · QQQ 자세히", expanded=False):
            st.markdown(render_macro_cards_html(all_risk_indicators), unsafe_allow_html=True)
            st.markdown(
                f"- **QQQ 옵션이 보는 범위:** 단기 {range_text(q_s)} {until_text(q_s)} · 중장기 {range_text(q_l)} {until_text(q_l)}\n"
                f"- **QQQ 하락 주의선:** `{q_al_lbl}` ({q_cush_txt}). 지수는 이 아래에서 다음 날 움직임이 약 33% 더 컸습니다. 브리핑 종합 분석의 조건으로만 씁니다."
            )


# ==================== MENU 1-0: 휴장일 뉴스 브리핑 ====================
show_last = True
if menu == "📰 브리핑" and HOLIDAY_VIEW:
    try:
        since = _news_window(price_date)[0] if price_date else time.time() - 3 * 86400
    except ValueError:
        since = time.time() - 3 * 86400
    with st.spinner("🗞️ 휴장 중 나온 기사를 모으는 중입니다…"):
        h_news = fetch_holiday_news(since)
    h_mine, h_world = holiday_digest(h_news["items"], watch_tickers)
    us_today = datetime.now(US_TZ).date()
    why_closed = "주말" if us_today.weekday() >= 5 else "공휴일"
    last_txt = f"{int(price_date[5:7])}/{int(price_date[8:10])}" if price_date else "지난 거래일"
    st.markdown(
        f'<div class="conclusion-box" style="border-left-color:#a78bfa;">'
        f'<div style="font-size:12px; color:#c4b5fd; font-weight:700; margin-bottom:4px;">🗞️ 휴장일 뉴스 브리핑 · 미국 증시 {why_closed} 휴장</div>'
        f'<div style="font-size:15.5px; font-weight:800; line-height:1.45;">오늘은 새 시세가 없어, {last_txt} 마감 뒤 나온 주요 기사만 모았습니다.</div>'
        f'<div style="font-size:12.5px; color:#cbd5e1; margin-top:5px;">다음 개장: {kst_text(next_open_ts(), "%m/%d %H:%M KST")} · 기사 확인 {kst_text(h_news["ts"], "%H:%M") if h_news["ts"] else "-"} (30분마다 새로 읽음)</div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    if h_news["state"] == "down":
        st.warning("⚠️ 뉴시스·한국경제·WSJ 기사 목록을 받지 못했습니다. 30분 뒤 다시 열어 주세요.")
    elif not h_mine and not h_world:
        st.info(f"ℹ️ {last_txt} 마감 뒤 나온 미국·세계 경제 주요 기사가 아직 없습니다.")
    if h_mine:
        st.markdown("##### 📌 관심 종목 관련")
        st.markdown(f'<div class="stock-card">{holiday_news_html(h_mine)}</div>', unsafe_allow_html=True)
    if h_world:
        st.markdown("##### 🌐 시장 · 경제 주요 기사")
        st.markdown(f'<div class="stock-card">{holiday_news_html(h_world)}</div>', unsafe_allow_html=True)
    if h_mine or h_world:
        st.caption("뉴시스(국제)·한국경제(증권)·WSJ(마켓) 기사 목록에서 미국·세계 경제와 관심 종목 기사만 골랐습니다. 제목만 모은 것이라 해석은 붙이지 않았습니다.")
        with st.expander("📋 단톡방 · 메모장 복사용 휴장일 뉴스", expanded=False):
            lines = [f"[휴장일 뉴스 브리핑] {datetime.now(KST).strftime('%m/%d %H:%M')} KST · 미국 증시 {why_closed} 휴장 (다음 개장 {kst_text(next_open_ts(), '%m/%d %H:%M')})"]
            for head, rows in (("■ 관심 종목 관련", h_mine), ("■ 시장 · 경제", h_world)):
                if rows:
                    lines += ["", head] + [f"- {'[' + ','.join(r['watch']) + '] ' if r.get('watch') else ''}{r['title']} ({r['src']} {kst_text(r['ts'], '%m/%d %H:%M')})\n  {r['link']}" for r in rows]
            lines += ["", "※ 기사 제목만 모은 것입니다. 투자 판단과 책임은 본인에게 있습니다."]
            render_code_wrapped("\n".join(lines))
    show_last = st.toggle(f"📊 지난 거래일({last_txt}) 마감 분석도 보기", key="holiday_show_last")


# ==================== MENU 1: 마감 브리핑 + 신용 스프레드 정밀 분석 ====================
if menu == "📰 브리핑" and show_last:
    indices = parse_specs_from_batch(price_map, INDEX_SPECS)
    kr_markets = parse_specs_from_batch(price_map, KR_MARKET_SPECS)
    sectors = parse_sectors_from_batch(price_map)

    written = load_auto_briefing()
    written = written if written and written["day"] == price_date else None  # 다른 날 결론은 보여 주지 않는다
    day_news = None
    if not written:  # 결론이 아직 없을 때만 기사 제목에서 이유를 뽑는다
        with st.spinner("📰 마감 기사를 찾는 중입니다…"):
            day_news = fetch_market_news(price_date)
    analysis = generate_daily_analysis(indices, macro_data, credit_diag, sectors, core_data, watch_tickers, price_map, cal_rows, day_news, credit_data)

    if not analysis["ok"]:
        st.error(
            "⛔ 야후에서 S&P 500 또는 QQQ 시세를 받지 못했습니다. 잘못된 결론을 막기 위해 "
            "오늘의 결론·시나리오·복사용 브리핑을 만들지 않았습니다. 1–2분 뒤 맨 위 🔄 새로고침을 눌러 주세요."
        )
        st.markdown(
            f"- **확인 못한 항목:** {', '.join(analysis['missing'])}\n"
            f"- **다음 판정 이벤트:** {analysis['next_events']}"
        )
        st.markdown("##### 💳 신용 스프레드 3단 방화벽 진단 (FRED)")
        st.markdown(render_credit_analysis_html(credit_diag), unsafe_allow_html=True)
        show_fred_status(fred_info)
        st.stop()

    view = analysis["view"]
    if written:
        st.markdown(auto_briefing_html(written), unsafe_allow_html=True)
    no_news = "" if written or analysis["news_part"] else f'{NEWS_WHY_NOT[day_news["state"]]} 뉴스는 빼고 봤습니다.' + (" 15분쯤 뒤에 다시 열면 기사가 붙습니다." if day_news["state"] == "wait" else "")
    box_rows = "".join(
        f'<div style="margin-top:7px;">{icon} <b style="color:#7dd3fc;">{name}</b> {html.escape(text)}</div>'
        for icon, name, text in (("📰", "뉴스", analysis["news_part"] or no_news), ("📊", "시장", analysis["market"]), ("💳", "신용", view["credit"])) if text
    )
    box_links = "".join(
        f'<div>📰 {i["tag"]}<a href="{html.escape(i["link"])}" target="_blank" rel="noopener" style="color:#7dd3fc; text-decoration:none;">{html.escape(i["title"])} ↗</a> '
        f'<span style="color:#94a3b8;">({i["src"]} {kst_text(i["ts"], "%m/%d %H:%M")})</span></div>'
        for i in news_links(analysis["news"])
    )
    box_color = {"🟢": "#22c55e", "🟡": "#facc15", "🔴": "#ef4444"}.get(view["light"], "#94a3b8")
    calc = st.expander("🚦 앱이 계산한 위험 색과 시나리오", expanded=False) if written else st.container()  # 결론이 있으면 계산값은 접어 둔다
    calc.markdown(
        f'<div class="conclusion-box" style="border-left-color:{box_color};">'
        f'<div style="font-size:12px; color:#38bdf8; font-weight:700; margin-bottom:4px;">'
        f'{"🚦 과거 기록으로 본 위험 색" if written else "🧩 종합 분석"} ({html.escape(price_date)} 정규장{" · 조기 마감" if price_date in US_EARLY_CLOSE else ""} · {"" if written else "뉴스 + "}시장 + 신용)</div>'
        f'<div style="font-size:17px; font-weight:800; line-height:1.45; margin-bottom:5px;">{html.escape(view["head"])}</div>'
        f'<div>{html.escape(view["body"])}</div>'
        f'<div style="margin-top:9px; padding-top:3px; border-top:1px solid #334155; font-size:13.5px; line-height:1.6;">{box_rows}</div>'
        f'<div style="font-size:12px; margin-top:8px; line-height:1.55;">{box_links}</div>'
        f'<div style="font-size:11px; color:#94a3b8; margin-top:6px;">※ 색은 2007–2026년 기록으로 정{"합니다" if written else "하고, 뉴스 이유는 기사 제목에서 뽑았습니다"}. 앞날을 맞힌다는 뜻은 아닙니다.</div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    with st.expander("📖 종합 분석 색은 이렇게 정합니다", expanded=False):
        odds_row = lambda k: " | ".join(f"{'🟢' if DROP_ODDS[k][w] <= 10 else '🟡' if DROP_ODDS[k][w] <= 30 else '🔴'} {DROP_ODDS[k][w]}번" for w in (False, True))
        st.markdown(
            f"""
            S&P 500이 **석 달 안에 10% 넘게 빠진 적이 100번 중 몇 번**이었는지로 정합니다. 평소는 {DROP_USUAL}번입니다(2007-11–2026-09, 4,737거래일).

            | S&P 500 위치 | 신용이 안 나빠짐 | 신용이 나빠지는 중 |
            |---|---|---|
            | 200일선보다 2% 넘게 위 | {odds_row("위")} |
            | 200일선 위아래 2% 안 | {odds_row("중간")} |
            | 200일선보다 2% 넘게 아래 | {odds_row("아래")} |

            - **신용이 나빠지는 중:** 하이일드(HY) 스프레드가 한 달 새 15bp 넘게 벌어진 때입니다. 과거에는 높고 낮음보다 벌어지는 중인지가 더 도움이 됐습니다.
            - **빨간불은 팔라는 신호가 아닙니다.** 석 달 뒤 평균 수익은 🟢 +2.7% · 🟡 +2.9% · 🔴 +2.0%로 비슷했고, 크게 흔들린 적이 많았을 뿐입니다. 한꺼번에 사지 않는 데 쓰세요.
            - **색은 자주 바뀝니다.** 한 색이 보통 5거래일쯤 갔습니다. 초록불 뒤에 크게 빠진 적도 있습니다.
            - **뉴스는 색을 바꾸지 않습니다.** 왜 움직였는지만 설명합니다. 과거 기사 기록이 없어 시험해 보지 못했습니다.
            - FRED가 최근 3년만 공개해서, 그 전 신용은 채권 ETF(HYG·IEI) 움직임으로 대신 셌습니다.
            """
        )

    calc.markdown(
        f"- **색이 바뀌는 조건:** {view['flip'] or '200일선을 계산하지 못했습니다'}\n"
        f"- **기본 시나리오:** {analysis['base_case']}\n"
        f"- **반대 시나리오:** {analysis['bear_case']}\n"
        f"- **판단을 바꿀 조건:** {analysis['flip_conds']}\n"
        f"- **다음 판정 이벤트:** {analysis['next_events']}"
    )
    if analysis["missing"]:
        st.warning(f"⚠️ 확인 못한 항목이 있어 결론에 반영하지 않았습니다: {', '.join(analysis['missing'])}")

    # 신용 스프레드 3단 방화벽 정밀 분석 패널 (수치 + 해석 + 90일 추이 차트)
    st.markdown("##### 💳 신용 스프레드 정밀 분석 (HY 전체 · Single-B · CCC 3단 방화벽)")
    st.markdown(render_credit_analysis_html(credit_diag), unsafe_allow_html=True)
    st.markdown(render_macro_cards_html(credit_data), unsafe_allow_html=True)

    if not credit_hist_df.empty and len(credit_hist_df) >= 5:
        st.plotly_chart(build_credit_trend_chart(credit_hist_df), use_container_width=True, config={"displayModeBar": False})
    show_fred_status(fred_info)

    with st.expander("📖 신용 스프레드 10초 읽는 법 (왜 HY·Single-B·CCC를 같이 보나?)", expanded=False):
        st.markdown(
            """
            - **신용 스프레드(OAS)란?** 미국 국채(안전 금리) 대비 기업이 돈을 빌릴 때 추가로 얹어주는 **위험 이자(부도 보험료)**입니다. 숫자가 높을수록 기업 자금 조달이 힘들어졌다는 뜻입니다.
            - **1단계 — CCC 이하 (최하위 한계기업):** 빚이 많고 현금흐름이 약한 기업·네오클라우드·취약 중소기업이 가장 먼저 타격을 받습니다. *(장기 평균 ~1,099bp · 경계 1,200bp · 위험 1,500bp)*
            - **2단계 — Single-B (중간 방화벽):** 최하위 기업의 위기가 일반 정크·중견기업으로 번지는지 가르는 중간 경계선입니다. *(경계 430bp · 위험 550bp)*
            - **3단계 — HY 전체 (미국 기업 신용 전반):** 이 수치까지 450–500bp를 넘어가면 국지적 조정이 아니라 **시스템 전반의 신용 경색**으로 해석합니다. *(장기 평균 ~514bp · 안정 350bp 이하 · 위험 450bp 이상)*
            """
        )

    st.markdown("##### 📊 미국 주요 지수 마감 (정규장)")
    idx_cards = []
    for item in indices:
        if item.get("ok"):
            c_col = "#4ade80" if item["chg_pct"] >= 0 else "#f87171"
            idx_cards.append(
                f'<div class="stock-cell"><span class="stock-cell-label">{html.escape(item["label"])}</span>'
                f'<span class="stock-cell-val">{html.escape(item["val_str"])} '
                f'<span style="color:{c_col}; font-size:12px;">({item["chg_pct"]:+.2f}%)</span></span></div>'
            )
        else:
            idx_cards.append(
                f'<div class="stock-cell"><span class="stock-cell-label">{html.escape(item["label"])}</span>'
                f'<span class="stock-cell-val" style="color:#64748b;">⚪ 확인 못함</span></div>'
            )
    st.markdown(f'<div class="stock-grid" style="margin-bottom:8px;">{"".join(idx_cards)}</div>', unsafe_allow_html=True)

    st.markdown("##### 🇰🇷 환율 · 국내 증시 스냅샷")
    kr_cards = []
    for item in kr_markets:
        if item.get("ok"):
            c_col = "#4ade80" if item["chg_pct"] >= 0 else "#f87171"
            kr_cards.append(
                f'<div class="stock-cell"><span class="stock-cell-label">{html.escape(item["label"])}</span>'
                f'<span class="stock-cell-val">{html.escape(item["val_str"])}<br>'
                f'<span style="color:{c_col}; font-size:11.5px;">({item["chg_pct"]:+.2f}%)</span></span></div>'
            )
        else:
            kr_cards.append(
                f'<div class="stock-cell"><span class="stock-cell-label">{html.escape(item["label"])}</span>'
                f'<span class="stock-cell-val" style="color:#64748b;">⚪ 확인 못함</span></div>'
            )
    st.markdown(f'<div class="stock-grid-3" style="margin-bottom:10px;">{"".join(kr_cards)}</div>', unsafe_allow_html=True)

    st.markdown(f"##### 🧭 {analysis['n_sec']}개 섹터 강약 ({analysis['up_cnt']}상승 · {analysis['dn_cnt']}하락)")
    if sectors:
        st.markdown(f"- **강세 주도:** {analysis['lead_sec']}\n- **상대 부진:** {analysis['lag_sec']}")
        sdf = pd.DataFrame(sectors)
        s_cols = ["#22c55e" if v >= 0 else "#ef4444" for v in sdf["chg_pct"]]
        max_abs = max(1.0, float(sdf["chg_pct"].abs().max()) * 1.25)
        fig_s = go.Figure(go.Bar(
            x=sdf["chg_pct"], y=sdf["name"], orientation="h",
            marker_color=s_cols, text=[f"{v:+.1f}%" for v in sdf["chg_pct"]],
            textposition="outside",
        ))
        fig_s.update_layout(
            height=270, margin=dict(l=5, r=30, t=10, b=10),
            yaxis=dict(autorange="reversed"),
            xaxis=dict(range=[-max_abs, max_abs], title="등락률 (%)"),
            template="plotly_dark",
        )
        st.plotly_chart(fig_s, use_container_width=True)
    else:
        st.caption("섹터 ETF 데이터를 불러오지 못했습니다.")

    st.markdown("##### ⚡ 핵심 엇박자 (다이버전스) & 추세")
    if analysis["divergences"]:
        for dv in analysis["divergences"]:
            st.warning(f"⚠️ {dv}")
    elif analysis["can_judge_div"]:
        st.success("🟢 지수·반도체·금리·신용 간 뚜렷한 엇박자 없음")
    if not analysis["can_judge_div"]:
        st.info("⚪ 반도체(SOX)·VIX·10년 금리 중 받지 못한 값이 있어 엇박자를 모두 판정하지는 못했습니다.")

    st.markdown(
        f"- **지수 추세 (50·200일선):** S&P {analysis['spx_trend']} · QQQ {analysis['qqq_trend']} · 러셀 {analysis['rut_trend']}\n"
        f"- **관심 종목 추세:** 🟢 50·200일↑({', '.join(analysis['above_all']) or '없음'}) · "
        f"🟡 혼조({', '.join(analysis['between_ma']) or '없음'}) · "
        f"🔴 약세({', '.join(analysis['below_all']) or '없음'})"
        + (f" · 🆕 상장초기/20일선({', '.join(analysis['short_only'])})" if analysis["short_only"] else "")
    )

    with st.expander("📋 단톡방 · 메모장 복사용 마감 브리핑 (펼쳐서 우측 상단 복사)", expanded=False):
        briefing_txt = build_structured_briefing(
            analysis, credit_diag, indices, kr_markets, macro_data, credit_data, core_data, watch_tickers, price_date, opt_source_str
        )
        if written:
            briefing_txt = "\n".join([f"📝 {written['head']}", written["verdict"], f"- 좋아지는 쪽: {written['up']}", f"- 나빠지는 쪽: {written['down']}", *[f"· {x['name']}: {x['text']}" for x in written["body"]], *[f"- {x}" for x in written["watch"]], "", briefing_txt])
        render_code_wrapped(briefing_txt)

    with st.expander("🗞️ 종목별 최신 영문 뉴스 헤드라인 보기", expanded=False):
        ntk = st.selectbox("뉴스 볼 종목", watch_tickers, index=None, placeholder="종목을 고르면 그때 불러옵니다")
        news_list = fetch_ticker_news(ntk, limit=5) if ntk else []
        if not ntk:
            st.caption("야후 요청을 아끼려고, 고른 종목의 뉴스만 불러옵니다.")
        elif news_list:
            for n in news_list:
                dtag = f"`{n['date']}` " if n["date"] else ""
                if n["link"]:
                    st.markdown(f"- {dtag}**[{n['title']}]({n['link']})** *(출처: {n['publisher']})*")
                else:
                    st.markdown(f"- {dtag}**{n['title']}** *(출처: {n['publisher']})*")
        else:
            st.caption("현재 조회되는 최신 뉴스가 없거나 야후 뉴스가 일시 지연 중입니다.")


# ==================== MENU 2: 관심종목 한눈에 (커스텀 URL 북마크 지원) ====================
elif menu == "🗺️ 관심종목":
    with st.expander("ℹ️ 옵션 갱신 시각 · 날짜 안내", expanded=False):
        st.caption(
            f"🕘 목록 종목의 옵션 값은 거래일마다 장 시작 45분 후({mark_kst(0)})와 마감 후({mark_kst(1)}), 하루 2번만 바뀝니다 (한국 시간 · 서머타임 자동 반영). 시세는 15분 지연됩니다. "
            "새로고침하거나 종목검색에서 골라도 옵션은 다시 묻지 않습니다. 단, 야후가 막혀 OCC로 받은 종목은 앱을 열거나 새로고침할 때 30분 간격으로 최대 3번 야후에 다시 묻습니다. 목록에 없는 종목만 검색할 때 조회합니다."
        )
        st.caption("🗓️ 실적일과 락업 날짜는 한국시간입니다. 옵션 만기(예: 1/15까지)는 증권사 주문 화면과 같은 미국 날짜이고, '미국 2/3'처럼 적힌 실적일은 발표 시각을 몰라 바꾸지 못한 것입니다.")
    retry_syms = by_state["occ"] + not_live
    if retry_syms and not options_due(watch_tickers, price_map):
        if st.button(f"🔄 야후에서 다시 받아 보기 ({len(retry_syms)}종목)", use_container_width=True):
            st.session_state.do_scan = True
            st.rerun()
    if st.session_state.scan_note:
        st.info(st.session_state.scan_note)
        st.session_state.scan_note = ""

    with st.expander("🔖 내 종목 목록 바꾸기 · 북마크 URL 만들기", expanded=False):
        st.caption("쉼표(,)로 구분해 최대 15개 미국 티커를 넣으면 주소창에 `?tickers=...`가 자동 저장됩니다. 이 주소를 홈 화면에 추가하거나 친구에게 공유하면 각자 종목으로 열립니다.")
        with st.form("watchlist_edit_form"):
            wl_in = st.text_input("관심 티커 목록", value=", ".join(watch_tickers))
            b1, b2 = st.columns(2)
            apply_wl = b1.form_submit_button("✅ 목록 적용", use_container_width=True)
            reset_wl = b2.form_submit_button("↩️ 기본 9종목 복원", use_container_width=True)
            if apply_wl:
                parsed_wl = parse_ticker_list(wl_in)
                if parsed_wl:
                    update_watchlist(parsed_wl)
                    st.rerun()
            elif reset_wl:
                update_watchlist(list(DEFAULT_TICKERS))
                st.rerun()
        st.code(f"?tickers={','.join(watch_tickers)}", language="text")

    if by_state["occ"]:
        st.info(
            "🔁 야후 옵션이 막혀 **OCC(미국 옵션 청산소) 공식 미결제약정**으로 자동 전환했습니다. "
            "미결제약정은 실제 값이고, 예상 범위와 검토가는 변동성을 추정해 계산한 값입니다."
        )
    if not_live and not options_due(watch_tickers, price_map):
        show_level = st.error if (saved_expired and by_state["saved"]) else st.warning
        show_level(f"⚠️ 최신 옵션이 아닌 종목이 있습니다. {old_txt}. 야후와 OCC에서 쓸 만한 값을 받지 못했고, 나중에 자동으로 다시 시도합니다.")

    table_rows, risk_rows = [], []
    for sym in watch_tickers:
        if sym not in core_data:
            st.warning(f"⚪ **{sym}**: 야후에서 시세를 불러오지 못했습니다. 미국 상장 티커인지 확인해 주세요.")
            continue
        sp, cg, _, sr, lr = core_data[sym]
        price_ok = sr.get("price_live", True)
        st_b = status_of(sp, sr, None)
        risk = month_risk(sym, sr, lr)
        cg_col = "#94a3b8" if cg is None else ("#4ade80" if cg >= 0 else "#f87171")
        cg_txt = fmt_chg(cg) if price_ok else sr.get("price_note", "")

        liq_tag = ' <span class="meta-badge-warn">유동성 얇음</span>' if sr.get("low_liquidity") else ""
        cells = review_cells_html(sym, sr, lr, sp)
        cells_note = '<div style="font-size:11px; color:#94a3b8; margin-top:6px;">검토가는 추천이 아닌 참고 가격 · 괄호는 지금 주가와 차이</div>' if cells else ""
        more_html = (
            f'<details class="more-box"><summary>🔧 자세히 보기 (하루 움직임 · 급락 빈도{" · 매수·매도 검토가" if cells else ""})</summary>'
            f'<div class="stock-grid">'
            f'<div class="stock-cell"><span class="stock-cell-label">🌊 하루 움직임</span>'
            f'<span class="stock-cell-val">{html.escape(vol_line(sr, lr, (price_map.get(sym) or {}).get("hv20")).replace("🌊 ", "").replace("옵션이 보는 하루 움직임 ", "옵션 "))}</span></div>'
            f'<div class="stock-cell"><span class="stock-cell-label">🎲 한 달 안에 10% 넘게 빠진 적</span>'
            f'<span class="stock-cell-val">{risk_label(sym, risk, sr) if price_ok else "현재가 확인 못함"}</span></div>'
            f'{cells}'
            f'</div>{cells_note}</details>'
        )
        card_html = (
            f'<div class="stock-card">'
            f'<div class="stock-card-head">'
            f'<div><span style="font-size:17px; font-weight:800;">{html.escape(sym)}</span> '
            f'<span style="font-size:15px; font-weight:700; margin-left:6px;">${sp:,.2f}</span> '
            f'<span style="font-size:13px; color:{cg_col}; font-weight:600;">({html.escape(cg_txt)})</span>{liq_tag}</div>'
            f'<div style="font-size:12.5px; font-weight:700;">{st_b}</div>'
            f'</div>'
            f'{caution_line_html(price_map.get(sym)) if price_ok else ""}'
            f'<div class="stock-grid">'
            f'<div class="stock-cell"><span class="stock-cell-label">⚡ 단기 예상 범위 ({until_text(sr)})</span>'
            f'<span class="stock-cell-val">{range_text(sr)}{event_tags_html(sym, sr)}</span></div>'
            f'<div class="stock-cell"><span class="stock-cell-label">🏔️ 중장기 예상 범위 ({until_text(lr)})</span>'
            f'<span class="stock-cell-val">{range_text(lr)}{event_tags_html(sym, lr)}</span></div>'
            f'</div>'
            f'<div style="font-size:11px; color:#94a3b8; margin-top:6px;">옵션 기준: {html.escape(option_source_text(sr))}</div>'
            f'{more_html}'
            f'</div>'
        )
        st.markdown(card_html, unsafe_allow_html=True)

        review_cols = {}
        for r_, key, term in ((sr, "s", "단기"), (lr, "l", "중장기")):
            for side, word in (("buy", "매수"), ("sell", "매도")):
                v = review_view(sym, r_, sp, side, key)
                review_cols[f"{word} 검토가({term})"] = f"{v['price']} ({v['gap']})" if v else "-"
        table_rows.append({
            "종목": sym, "상태": st_b, "현재가($)": round(sp, 2), "등락": fmt_chg(cg, 1),
            "200일선": ma200_text(price_map.get(sym)) if price_ok else "확인 못함",
            "한 달 안 10% 하락": risk_text(sym, risk) if price_ok else "확인 못함",
            "단기 범위": f"{range_text(sr)} · {until_text(sr)}",
            "중장기 범위": f"{range_text(lr)} · {until_text(lr)}",
            **review_cols,
            "옵션 기준": option_source_text(sr),
        })
        if risk is not None:
            risk_rows.append({"symbol": sym, "risk": risk})

    if risk_rows and st.checkbox("🔧 급락 빈도 비교 그래프 보기", value=False, key="risk_chart_on"):
        rdf = pd.DataFrame(risk_rows).sort_values("risk", ascending=True)
        fig_c = go.Figure(go.Bar(
            x=rdf["symbol"], y=rdf["risk"], marker_color=["#ef4444" if v >= 25 else "#f59e0b" if v > 10 else "#38bdf8" for v in rdf["risk"]],
            text=[f"{v}번" for v in rdf["risk"]], textposition="outside",
        ))
        fig_c.add_hline(y=RISK_USUAL[False], line_dash="dot", line_color="#94a3b8", annotation_text=f"개별주 평소 {RISK_USUAL[False]}번")
        fig_c.update_layout(
            title="한 달 안에 10% 넘게 빠진 적 (과거 100번 중 몇 번)",
            height=290, margin=dict(l=12, r=12, t=45, b=20),
            yaxis=dict(range=[0, float(rdf["risk"].max()) + 12], title="100번 중"),
            template="plotly_dark",
        )
        st.plotly_chart(fig_c, use_container_width=True)
        st.caption("옵션 변동성이 지금과 비슷했던 날(지수는 200일선 위치가 같았던 날) 뒤 21거래일을 센 값입니다. 앞날을 맞힌다는 뜻은 아닙니다.")

    if table_rows:
        with st.expander("📋 PC·태블릿용 전체 비교표 보기", expanded=False):
            st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)

    st.caption("ℹ️ 이 앱은 사라·팔라를 정해 주지 않습니다. 예상 범위는 '이만큼 흔들릴 수 있다'는 폭이지, 지지선·저항선이 아닙니다. 시장 요약은 📰 브리핑 탭에 있습니다.")
    st.caption(source_status_text())
    with st.expander("📖 판정 읽는 법 (v8.2에서 바뀜)", expanded=False):
        st.markdown(
            f"""
            앞날을 맞히는 판정이 아니라, **지금 자리와 위험**을 보여 주는 표시입니다.

            - **📈 오르는 흐름 · ↔️ 200일선 갈림길 · 📉 내리는 흐름:** 주가가 최근 200거래일 평균(200일선)보다 2% 넘게 위인지, 위아래 2% 안인지, 2% 넘게 아래인지입니다
            - **🎲 한 달 안에 10% 넘게 빠진 적:** 옵션 변동성이 지금과 비슷했던 날 뒤 21거래일을 센 값입니다. 평소는 개별주 100번 중 {RISK_USUAL[False]}번, 지수 {RISK_USUAL[True]}번입니다. 지수는 200일선 위치로 셌습니다
            - **단기·중장기 예상 범위:** 옵션 가격으로 거꾸로 계산한 범위입니다. 과거에는 10번 중 7번이 만기 때 이 안에서 끝났습니다. 이 범위의 끝이 지지선·저항선이라는 뜻은 아닙니다
            - **📐 옵션 변동성:** 장중에는 야후 값을, 장이 닫힌 뒤에는 마지막으로 거래된 옵션 가격에서 직접 계산한 값을 씁니다. 거래가 드물어 믿기 어려우면 '추정'이라고 적습니다
            - **📢 실적 포함:** 다음 실적 발표일이 그 범위의 만기 전에 있다는 표시입니다. 그 범위에는 시장이 예상하는 실적 반응까지 들어 있습니다. '예상'이 붙으면 회사가 날짜를 아직 확정하지 않은 것입니다
            - **🔓 락업 해제 포함:** 상장 전 주주의 주식이 팔 수 있게 풀리는 날이 그 범위 기간 안에 있다는 표시입니다. 📅 일정 탭에 적힌 날짜로 붙입니다. 매물이 몰리면 크게 흔들릴 수 있지만, 이 앱이 과거 기록으로 시험한 규칙은 아닙니다
            - **🔧 자세히 보기:** 하루 움직임·급락 빈도·매수·매도 검토가는 카드 아래를 눌러야 보입니다
            - **🌊 하루 움직임:** 옵션이 보는 하루 움직임과 최근 20일 실제 움직임입니다. 둘이 크게 달랐던 때도, 그 뒤 실제 움직임은 옵션 쪽에 가까웠습니다
            - **⚠️ 매수 주의:** 주가가 200일선보다 아래에 있다는 표시입니다. 매수 금지가 아니라, 더 깊이 빠질 수 있으니 나눠서 보라는 뜻입니다. 이때는 매수 검토가도 흐리게 보입니다
            - **🛒 매수 · 💰 매도 검토가:** 옵션 값으로 계산한 참고 가격이며 추천이 아닙니다 (읽는 법과 과거 시험 결과는 종목검색 탭에 있습니다)

            **바닥·천장·주의선·풋/콜·옵션 중심가를 화면에서 뺀 이유** (개별주 20종목, 2010–2026년)

            - 단기 바닥이 7거래일 안에 종가로 깨진 비율은 27%로, **같은 거리의 아무 가격과 똑같았습니다**
            - '안정 구간'이던 날 뒤 한 달 안에 10% 넘게 빠진 적은 100번 중 18번으로, 평소(19번)와 거의 같았습니다
            - 천장을 넘은 날 뒤 한 달 수익도 평균 2.4%로, 평소(2.3%)와 같았습니다
            - 주가가 옵션 중심가 쪽으로 움직인 적은 49%로 동전 던지기와 같았고, 풋/콜 비율은 종목마다 늘 치우쳐 있어(지수는 늘 1 이상, 메타는 늘 0.85 이하) 방향을 알려 주지 못했습니다
            - 하락 주의선 아래에서 다음 날 움직임은 개별주가 9% 더 컸을 뿐이라 카드에서 뺐습니다. 지수(33%)는 브리핑 종합 분석의 조건으로만 남겼습니다
            - 바닥·천장은 매수·매도 검토가 계산에만 씁니다. 종목검색의 만기별 콜·풋 표도 쌓인 위치만 보여 주며 판정에는 쓰지 않습니다

            옵션 기록 출처: SpyForecast (spyforecast.com). 계산은 이 앱이 따로 했습니다.
            """
        )


# ==================== MENU 3: 종목 검색 · 쉬운 가격 지도 ====================
elif menu == "🔍 종목검색":
    form_box, pick_box = st.container(), st.container()  # 화면에는 검색창이 먼저, 실행은 빠른 선택이 먼저 (고른 종목을 검색창에 넣어야 해서)
    with pick_box:
        if hasattr(st, "pills"):
            def _use_pick():
                if st.session_state.quick_pick:
                    st.session_state.active_ticker = st.session_state.ticker_input = st.session_state.quick_pick

            st.session_state.quick_pick = st.session_state.active_ticker if st.session_state.active_ticker in watch_tickers else None
            st.pills("빠른 선택", watch_tickers, key="quick_pick", on_change=_use_pick, label_visibility="collapsed")
        else:
            picked_sel = st.selectbox("관심 종목 빠른 선택", ["직접 입력"] + watch_tickers, label_visibility="collapsed")
            if picked_sel != "직접 입력" and picked_sel != st.session_state.active_ticker:
                st.session_state.active_ticker = picked_sel
                st.session_state.ticker_input = picked_sel
                st.rerun()
        if status_bad:
            st.markdown(status_html, unsafe_allow_html=True)

    with form_box, st.form("ticker_search_form", clear_on_submit=False):
        sc1, sc2, sc3 = st.columns([3, 1, 1])
        typed = sc1.text_input(
            "미국 티커 검색", key="ticker_input", label_visibility="collapsed",
            placeholder="아무 미국 주식 티커 입력 (예: TSLA, AAPL, AVGO, SPY)",
        )
        submitted = sc2.form_submit_button("🔍 검색", use_container_width=True)
        retry_btn = sc3.form_submit_button("🔄 재조회", use_container_width=True)
        if submitted and typed.strip():
            st.session_state.active_ticker = norm_symbol(typed) or typed.strip().upper()
        elif retry_btn:
            if typed.strip():
                st.session_state.active_ticker = norm_symbol(typed) or typed.strip().upper()
            st.session_state.force_search_ticker = True
            if st.session_state.active_ticker in price_map:  # 이미 받아 둔 종목이면 주가부터 새로 받고 다시 그린다
                st.session_state.force_price = True
                st.rerun()

    ticker = st.session_state.active_ticker
    listed = ticker == "QQQ" or ticker in watch_tickers
    force_this = bool(st.session_state.force_search_ticker)
    st.session_state.force_search_ticker = False

    with st.spinner(f"{ticker} 주가 및 단기·중장기 옵션 가격 지도 조회 중..."):
        if ticker not in price_map:
            load_prices([ticker], force=force_this)
        px = price_map.get(ticker) or price_row(ticker)
        if not px:
            opt = get_options(ticker, None, None)
        elif listed:  # 목록 종목: 장 시작 45분 후·마감 후에 받아 둔 값만 보여 준다. 야후 값이 없을 때 재조회를 눌러야만 다시 묻는다
            opt = get_options(ticker, px["spot"], px.get("hv20"))
            if force_this and entry_state(opt) != "live":
                opt = get_options(ticker, px["spot"], px.get("hv20"), "retry")
        else:  # 목록에 없는 종목: 검색할 때 바로 조회
            opt = get_options(ticker, px["spot"], px.get("hv20"), "retry" if force_this else "need")

    short_r, long_r = None, None
    spot, day_high, chg_pct, hv20 = None, None, 0.0, None
    opt_state = entry_state(opt)
    expirations = opt["chains"]["exps"] if opt and opt.get("chains") else []

    if px:
        spot, day_high, chg_pct, hv20 = px["spot"], px["day_high"], px["chg_pct"], px["hv20"]
        if opt_state in ("live", "occ"):
            extra = {"scan_time": opt["when"], "plan": opt.get("plan"), "price_live": True, "gap200": ma200_gap(px), "bars": px.get("bars", 0), "day_high": day_high}
            short_r, long_r = {**opt["short"], **extra}, {**opt["long"], **extra}
            if opt_state == "occ":
                st.info(
                    "🔁 야후 옵션이 막혀 **OCC(미국 옵션 청산소) 공식 미결제약정**으로 자동 전환했습니다. "
                    "미결제약정은 실제 값이고, 예상 범위와 검토가는 변동성을 추정해 계산한 값입니다."
                )

        if px.get("src") == "alpaca":
            st.caption("🔁 주가 출처: Alpaca (야후가 시세까지 막아 자동 전환)")

    last_good = last_good_of(ticker, opt, opt_state)
    if short_r is None and (last_good or ticker in BASELINE_CHANNELS):
        spot, chg_pct, hv20, short_r, long_r = make_fallback_pair(ticker, px, last_good)
        day_high = short_r.get("day_high", spot)
        if short_r["price_live"]:
            st.warning(f"⚠️ 야후와 OCC에서 옵션을 받지 못해 옵션 값은 **{option_source_text(short_r)}**, 주가는 최신값으로 표시했습니다.")
        else:
            st.error("⛔ 야후에서 주가를 받지 못했습니다. 아래 숫자는 예전 값이라 판단에 쓰지 마세요.")

    elif spot is not None and short_r is None:
        short_r, long_r = make_hv_fallback_pair(spot, hv20, px, day_high=day_high)
        if opt_state == "none":
            st.info(f"ℹ️ '{ticker}'은(는) 상장된 옵션이 없는 종목입니다 (OCC 확인). **최신 주가 + HV20 기반 예상 범위**로 표시했습니다.")
        else:
            st.warning(f"⚠️ 야후와 OCC에서 '{ticker}'의 쓸 만한 옵션 데이터를 받지 못해 **최신 주가 + HV20 기반 예상 범위**를 먼저 표시했습니다. 10분쯤 뒤 `🔄 재조회`를 눌러 보세요.")

    if spot is None:
        if _resting("yahoo_px"):
            spare_tip = ""
            if not find_secret("alpaca_key"):
                spare_tip = " (Secrets에 Alpaca 무료 키를 넣어 두면 이럴 때도 조회됩니다)"
            elif _market_store().get("alpaca_bad"):
                spare_tip = " Alpaca 키가 맞지 않습니다. Secrets의 alpaca_key와 alpaca_secret을 확인해 주세요."
            why_txt = "야후가 시세까지 막고 있어" if _market_store().get("px_why") == "blocked" else "야후 시세가 잠시 응답하지 않아"
            st.error(f"⛔ {why_txt} '{ticker}' 주가를 받지 못했습니다. {kst_text(_resting('yahoo_px'), '%H:%M')} 이후 `🔄 재조회`를 눌러 주세요.{spare_tip}")
        else:
            st.error(f"⛔ '{ticker}'은(는) 야후에서 찾을 수 없는 종목입니다. 티커 철자를 확인해 주세요. 상장폐지됐거나 티커가 바뀐 종목일 수도 있습니다. (야후 시세는 정상입니다)")
    else:
        alert_line = short_r["alert_line"] or long_r["alert_line"]
        price_ok = short_r.get("price_live", True)
        st_badge = status_of(spot, short_r, alert_line)

        cg_col = "#94a3b8" if chg_pct is None else ("#4ade80" if chg_pct >= 0 else "#f87171")
        cg_txt = fmt_chg(chg_pct) if price_ok else short_r.get("price_note", "")
        src_badge = (
            f'<span class="meta-badge-warn">{"🔁" if long_r.get("opt_state") == "occ" else "⚠️"} {html.escape(long_r["source"])}</span>'
            if long_r.get("opt_state", "live") != "live" or long_r.get("iv_est")
            else f'<span class="meta-badge-ok">✅ {html.escape(option_source_text(long_r))}{" · 목록 종목" if listed else " · 검색해서 조회"}</span>'
        )
        liq_badge = (
            f' <span class="meta-badge-warn">⚠️ 유동성 얇음 (OI {short_r.get("tot_oi", 0):,})</span>'
            if short_r.get("low_liquidity") else ""
        )

        plan = private_plan_for(ticker)
        hit_txt = check_target_hit(plan, spot, day_high) if price_ok else ""
        hit_badge = f' <span class="meta-badge-hit">{html.escape(hit_txt)}</span>' if hit_txt else ""

        risk = month_risk(ticker, short_r, long_r)
        risk_line = f'🎲 한 달 안에 10% 넘게 빠진 적: <b>{risk_label(ticker, risk, short_r)}</b><br>' if risk is not None else ""
        e_day, e_sure = next_earn_day(ticker)
        e_in = earn_in_range(ticker, short_r) or earn_in_range(ticker, long_r)
        earn_line = (
            f'<div style="font-size:12.5px; color:#fcd34d; font-weight:700; margin-bottom:6px;">📢 다음 실적 {earn_kr(ticker, e_day)[0]}{"" if e_sure else " (예상일)"}'
            f'{" · 아래 " + ("단기·중장기" if earn_in_range(ticker, short_r) else "중장기") + " 예상 범위에 실적 반응이 들어 있음" if e_in else ""}</div>'
            if e_day else ""
        )
        l_in = "단기·중장기" if lockup_in_range(ticker, short_r) else "중장기" if lockup_in_range(ticker, long_r) else ""
        l_days = lockup_days(ticker)
        date_note = "🗓️ 실적일과 락업 날짜는 한국시간입니다. 옵션 만기(예: 1/15까지)는 증권사 주문 화면과 같은 미국 날짜이고, '미국 2/3'처럼 적힌 실적일은 발표 시각을 몰라 바꾸지 못한 것입니다." if e_day or l_days else ""
        if l_days:
            l_txt = ", ".join(f"{int(d[5:7])}/{int(d[8:10])}" for d in l_days[:4]) + (" 등" if len(l_days) > 4 else "")
            earn_line += (
                f'<div style="font-size:12.5px; color:#c4b5fd; font-weight:700; margin-bottom:6px;">🔓 락업 해제 {l_txt}'
                f'{" · 아래 " + l_in + " 예상 범위 기간 안" if l_in else ""}</div>'
            )
        st.markdown(
            f'<div class="stock-card">'
            f'<div class="stock-card-head">'
            f'<div><span style="font-size:20px; font-weight:800;">{html.escape(ticker)}</span> '
            f'<span style="font-size:18px; font-weight:700; margin-left:6px;">${spot:,.2f}</span> '
            f'<span style="font-size:14px; color:{cg_col}; font-weight:600;">({html.escape(cg_txt)})</span></div>'
            f'<div style="font-size:13.5px; font-weight:700;">{st_badge}</div>'
            f'</div>'
            f'{caution_line_html(px) if price_ok else ""}'
            f'{earn_line}{src_badge}{liq_badge}{hit_badge}</div>',
            unsafe_allow_html=True,
        )

        plain_msg_html = md_bold_to_html(make_plain_comment(ticker, spot, short_r, long_r))
        st.markdown(
            f'<div class="conclusion-box" style="border-left-color:{"#f59e0b" if trend_side(short_r.get("gap200")) == "down" else "#38bdf8"};">'
            f'<div style="font-size:12px; color:#7dd3fc; font-weight:700; margin-bottom:4px;">💡 {html.escape(ticker)} 자동 생성 3초 요약</div>'
            f'<div>{plain_msg_html}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        if plan:
            t1_txt = f"1차 ${plan['t1']} ({plan.get('q1', 0)}주)" if plan.get("t1") else "1차 없음"
            t2_txt = f"2차 ${plan['t2']} ({plan.get('q2', 0)}주)" if plan.get("t2") else "2차 없음"
            st.info(f"🎯 **내 분할 매도 계획 ({ticker}):** {t1_txt} · {t2_txt}" + (f" | {plan.get('note', '')}" if plan.get("note") else ""))

        st.markdown(render_dual_channel_html(ticker, spot, short_r, long_r, plan), unsafe_allow_html=True)
        if date_note:
            st.caption(date_note)
        pile_box = st.container()  # 다른 내용이 먼저 뜨도록 자리만 잡아 두고 맨 끝에서 채운다

        more_box = st.expander("🔧 자세히 보기 (급락 빈도 · 하루 움직임 · 매수·매도 검토가 · 만기별 범위)", expanded=False)
        more_box.markdown(
            f'<div style="font-size:12.5px; color:#cbd5e1; margin-bottom:8px; line-height:1.65;">{risk_line}{html.escape(vol_line(short_r, long_r, hv20))}</div>',
            unsafe_allow_html=True,
        )
        box_html = review_box_html(ticker, short_r, long_r, spot, (px or {}).get("sma200"))
        if box_html:
            more_box.markdown(box_html, unsafe_allow_html=True)
            if more_box.checkbox("📖 매수·매도 검토가 읽는 법 · 과거 시험 결과", value=False, key=f"review_help_{ticker}"):
                more_box.markdown(
                    """
                    **공통**
                    - **어떻게 정하나:** 옵션이 예상하는 변동폭 근처(0.5–1.5배)에서 매수는 아래쪽 풋, 매도는 위쪽 콜이 가장 많이 쌓인 가격입니다. 업데이트 때 한 번 정하고 다음 업데이트까지 고정합니다.
                    - **과거 닿은 비율:** 2010–2026년 일봉에서 같은 거리에 지정가를 걸었을 때 만기 전에 닿은 비율입니다. 지수는 SPY, 개별주는 8종목(GOOGL·AMZN·META·NVDA·PLTR·INTC·DIS·BA)의 실제 옵션 변동성으로 셌습니다.
                    - **200일선 아래에서는 다른가:** 위와 아래를 따로 재서 지금 위치에 맞는 값을 보여 주지만, 거의 같았습니다. 예상 변동폭의 절반 거리에 건 중장기 매도가는 위에서 68%, 아래에서도 68%가 닿았습니다.

                    **🛒 매수**
                    - **닿아서 샀으면 유리했나:** 예상 하락폭만큼 낮은 가격에 산 뒤 3개월 수익은 아무 날에 산 것보다 SPY에서 1.5–2.7%p 높았고, 개별주에서는 차이가 우연 수준이었습니다.
                    - **기다리기만 했다면:** 개별주를 6개월 동안 이 가격에만 걸어 둔 쪽은 평균 +15%(단기)와 +8%(중장기), 바로 산 쪽은 +19%였습니다.
                    - **버티지 못한 예:** 2026년 10월에 NVDA에 중장기 매수가를 걸었다면 급락 때 모두 닿았고, 그 가격에 샀다면 만기까지 평균 31% 손실이었습니다.

                    - **⚠️ 매수 주의 표시:** 주가가 200일선 아래면 켜집니다. 개별주 5종목은 이런 때 3개월 안에 15% 이상 빠진 경우가 35%였습니다(위에서는 21%). META·NVDA·PLTR은 차이가 컸고 GOOGL·AMZN은 거의 없었습니다. 역배열과 이평 간격(확산·수렴)은 더해도 이 확률이 거의 그대로라 넣지 않았습니다.

                    **💰 매도**
                    - **팔고 나면 유리했나:** 예상 상승폭만큼 오른 가격에 판 뒤에도 3개월 동안 개별주는 평균 8–9%, SPY는 1–3% 더 올랐습니다. 꼭대기를 맞히는 가격이 아닙니다.
                    - **전부 팔려고 걸어 뒀다면:** 개별주는 6개월 뒤 평균 +2%(단기)와 +8%(중장기), 그냥 들고 있던 쪽은 +19%였습니다. 대신 나쁜 경우(하위 10%)는 −15%에서 −7%(단기)와 −10%(중장기)로 덜 잃었습니다.
                    - **하락은 막지 못함:** 2026년 10월에 NVDA에 중장기 매도가를 걸어 뒀다면 한 번도 닿지 않았고, 만기까지 평균 37% 하락을 그대로 맞았습니다.

                    **주의:** 지금 잘된 종목들로 시험해 결과가 실제보다 좋게 나왔을 수 있습니다. 수익 시험의 개별주는 실제 주가 변동성으로 대신했습니다. 앞으로의 수익을 보장하지 않습니다.
                    """
                )
        elif long_r.get("opt_state") in ("saved", "hv_fallback"):
            more_box.caption("🛒💰 옵션이 없는 종목이라 매수·매도 검토가를 계산할 수 없습니다." if opt_state == "none" else "🛒💰 매수·매도 검토가는 옵션 값을 받은 뒤에 표시됩니다.")

        show_pro = more_box.checkbox("📅 만기별 예상 범위 보기 (실적일이 낀 만기에서 변동성이 튀는지 확인)", value=False)
        if show_pro and expirations:
            term_exps = select_expirations_by_targets(expirations, [3, 12, 25, 45, 75], max_dte=110)
            t_rows = []
            for te in term_exps:
                tr = analyze_horizon(ticker, spot, te, wide=False, listed=listed, hv20=hv20)
                if tr:
                    tag = earn_in_range(ticker, tr)
                    t_rows.append({"만기일(미국)": te, "남은 날": tr["dte"], "예상 범위": f"${tr['em_low']:,.1f}–${tr['em_high']:,.1f}", "±%": round(tr["em_pct"], 1), "옵션 변동성(%)": round(tr["atm_iv"], 1), "실적": "포함" if tag else "", "락업 해제": "포함" if lockup_in_range(ticker, tr) else ""})
            if t_rows:
                more_box.dataframe(pd.DataFrame(t_rows), use_container_width=True, hide_index=True)
                more_box.caption("실적이 포함되기 시작하는 만기부터 옵션 변동성(%)이 툭 튀는 경우가 많습니다. 그 차이가 시장이 예상하는 실적 반응의 크기입니다.")

        if price_ok and st.toggle("🤖 AI에게 물어볼 글 만들기", key=f"ask_ai_{ticker}"):
            st.caption("이 화면·실적·시장 숫자를 넣은 질문입니다. 복사해서 클로드·제미나이·뮤즈에 붙여 넣으세요. 웹 검색이 되는 AI에서 가장 잘 됩니다.")
            ask_c1, ask_c2 = st.columns(2)
            ask_keep = st.session_state.setdefault("ask_keep", {})  # 종목을 바꿔도 고른 값을 기억한다 (이 접속 동안만)
            ask_term = ask_c1.selectbox("투자 기간", ASK_TERMS, index=ASK_TERMS.index(ask_keep.get("term", ASK_TERMS[1])), key=f"ask_term_{ticker}")
            ask_hold = ask_c2.selectbox("지금 이 종목", ASK_HOLDS, index=ASK_HOLDS.index(ask_keep.get(ticker, ASK_HOLDS[0])), key=f"ask_hold_{ticker}")
            ask_keep.update({"term": ask_term, ticker: ask_hold})
            with st.spinner("실적과 시장 숫자를 모으는 중..."):
                ask_fund = ticker in EARN_ETFS or ticker in LEVERAGED
                ask_name = "" if ask_fund else (get_earnings(ticker, ask=False)[0] or {}).get("name", "")
                ask_text = build_ai_question(ticker, ask_name, px, ask_term, ask_hold, [
                    ("주가와 옵션", ask_price_lines(ticker, spot, chg_pct, px, short_r, long_r)),
                    ("실적", ask_earning_lines(ticker, cal_dated)),
                    ("시장", ask_market_lines(price_map, macro_data, credit_data, qqq_alarm(q_spot, q_s, q_al) if q_live else ())),
                    ("30일 안 일정 (한국 날짜)", ask_event_lines(ticker, cal_rows)),
                    ("이 앱으로 해 본 과거 시험", [] if ask_fund else [ASK_RECORD]),
                ])
            render_code_wrapped(ask_text, 260)
            st.caption("오른쪽 위 복사 버튼을 누르면 전체가 복사됩니다. 평균 매수가나 비중까지 묻고 싶으면 AI 채팅창에 이어서 적으세요. 이 앱에는 적지도 저장하지도 않습니다.")


        with st.expander("📖 처음 보는 분을 위한 10초 설명 & 유의사항", expanded=False):
            st.markdown(
                """
                - **📈 흐름:** 주가가 200일선보다 2% 넘게 위면 오르는 흐름, 2% 넘게 아래면 내리는 흐름, 그 사이면 갈림길입니다.
                - **🎲 한 달 안에 10% 넘게 빠진 적:** 옵션 변동성이 지금과 비슷했던 날 뒤를 센 과거 비율입니다. 금액을 정할 때 씁니다.
                - **📊 옵션이 보는 범위:** 옵션 가격에서 거꾸로 계산한 범위입니다. 과거 개별주는 10번 중 7번이 이 안에서 끝났습니다. 범위의 끝은 지지선·저항선이 아닙니다.
                - **📢 실적 포함:** 다음 실적 발표일이 그 범위의 만기 전에 있다는 뜻입니다. 범위에 실적 반응까지 들어 있습니다.
                - **🔓 락업 해제 포함:** 상장 전 주주의 주식이 풀리는 날이 그 기간 안에 있다는 뜻입니다. 매물이 몰리면 평소보다 크게 흔들릴 수 있습니다.
                - **🔧 자세히 보기:** 급락 빈도·검토가·만기별 범위는 눌러야 보입니다. 처음이면 위의 흐름과 범위만 봐도 됩니다.
                - **🛒 매수 · 💰 매도 검토가:** 예상 범위의 0.5–1.5배 거리에서 옵션이 가장 많이 쌓인 가격입니다. 지정가를 걸 자리를 고를 때 쓰고, 그 가격에서 버티거나 막힌다는 뜻은 아닙니다.
                - **※ 유의사항:** Yahoo Finance 지연 데이터(막히면 OCC 공식 미결제약정) 기반 참고값입니다. 앞날을 맞히는 도구가 아니라 지금 얼마나 거친지 재는 도구입니다.
                """
            )


    if spot is not None and price_ok and opt_state != "none":
        piles, pile_src = expiry_piles(ticker)
        p_day, p_sure = next_earn_day(ticker)
        if piles and not p_sure and not (ticker in INDEX_ETFS or ticker in EARN_ETFS or ticker in LEVERAGED) and (not p_day or (date.fromisoformat(p_day) - datetime.now(US_TZ).date()).days <= 40):
            fetch_estimates(ticker)  # 발표가 가까운데 아직 예상일이면 확정됐는지 묻는다 (12시간에 1번)
        if piles:
            with pile_box.expander("📦 만기별 콜·풋: 거래 많은 가격 · 쌓인 가격", expanded=True):
                grew, grew_days = pile_changes(ticker)
                vols, vol_day = pile_volumes(ticker)
                st.markdown(piles_html(piles, spot, pile_earn_html(ticker, piles), grew, vols, vol_day), unsafe_allow_html=True)
                st.caption(
                    ("⚠️ OCC에서 받지 못해 야후에서 받은 만기만 보여 줍니다. " if pile_src == "part" else "만기는 미국 날짜입니다. QQQ는 매 거래일, 개별 종목은 보통 금요일이고 일부 대형주는 월·수요일에도 만기가 있습니다. ")
                    + "괄호는 지금 주가와의 거리와 계약 수입니다. "
                    + (f"📊 거래량은 미국 {vol_day} 하루 동안 사고판 수이고, 마감 뒤({mark_kst(1)})에 바뀝니다. " if vols else "")
                    + f"📦 남은 계약(미결제약정)은 장이 끝나도 바로 안 바뀌고, 밤사이 정산돼 다음 장 시작 업데이트({mark_kst(0)}) 때 바뀝니다. 콜·풋 우세도 남은 계약 기준입니다. "
                    "주가에서 너무 먼 가격(1주 안 만기 20%, 그 밖 40% 초과)은 비율과 순위에서 뺐습니다. "
                    + (f"🆕는 미국 {grew_days} 사이에 늘고 준 계약입니다. 새로 산 것인지 판 것인지는 알 수 없습니다. " if grew else "하루 새 늘고 준 양은 자동 저장이 이틀치 쌓이면 나옵니다. " if listed else "")
                    + "쌓인 위치를 보는 표이지, 오를지 내릴지를 알려 주는 신호는 아닙니다."
                )

    st.caption("ℹ️ 이 앱은 사라·팔라를 정해 주지 않습니다. 예상 범위는 '이만큼 흔들릴 수 있다'는 폭이지, 지지선·저항선이 아닙니다. 시장 요약은 📰 브리핑 탭에 있습니다.")
    st.caption(source_status_text())


# ==================== MENU 4: 실적 분석 ====================
elif menu == "📊 실적":
    ALL_VIEW = "전체 비교"
    earn_syms = [s for s in watch_tickers if s not in EARN_ETFS]
    if "earn_pick" not in st.session_state:
        st.session_state.earn_pick = ALL_VIEW
    picks = [ALL_VIEW] + earn_syms + [s for s in ("MU", "MSFT") if s not in earn_syms]
    current = st.session_state.earn_pick
    if hasattr(st, "pills"):
        got = st.pills("실적 볼 종목", picks, default=current if current in picks else None, label_visibility="collapsed")
    else:
        got = st.selectbox("실적 볼 종목", picks, index=picks.index(current) if current in picks else 0, label_visibility="collapsed")
        got = None if current not in picks and got == ALL_VIEW else got
    if got and got != current:
        st.session_state.earn_pick = got
        st.rerun()
    with st.form("earn_search_form", clear_on_submit=True):
        ec1, ec2 = st.columns([3, 1])
        earn_typed = ec1.text_input("실적 종목 검색", label_visibility="collapsed", placeholder="다른 미국 주식 티커 입력 (예: TSLA, AAPL, MSFT)")
        if ec2.form_submit_button("🔍 실적 보기", use_container_width=True) and earn_typed.strip():
            st.session_state.earn_pick = norm_symbol(earn_typed) or ALL_VIEW
            st.rerun()

    pick = st.session_state.earn_pick
    if pick == ALL_VIEW:
        st.caption(f"1년 전 같은 분기와 비교한 결과입니다. 자료는 회사 공시({EARN_BASE_DATE} 저장)이고, 분기에 한 번만 바뀝니다. 종목을 누르면 자세히 보입니다.")
        with st.spinner("새 분기 보고서가 있는지 확인하는 중... (하루 한 번)"):
            table = [(sym, get_earnings(sym, ask=bool(sec_mail()))[0]) for sym in earn_syms]
        waiting = [sym for sym, data in table if not data or earnings_age(data) > EARN_STALE_DAYS]
        results = [(sym, data, analyze_earnings(data, sym)) for sym, data in table if data]
        glance = []
        for verdict in ("🟢 좋아지는 실적", "🟡 엇갈리는 실적", "🔴 나빠지는 신호", "⚪ 비교 자료 부족"):
            names = [sym for sym, _, a in results if a["verdict"] == verdict]
            if names:
                glance.append(f"{verdict}: **{', '.join(names)}**")
        minus = [sym for sym, _, a in results if any(c["light"] == "🔴" and c["icon"] == "🏦" for c in a["checks"])]
        if minus:
            glance.append(f"⚠️ 설비투자까지 하고 나면 현금이 마이너스: **{', '.join(minus)}**. 투자한 돈이 매출과 이익으로 돌아오는지 다음 실적에서 볼 부분입니다.")
        if glance:
            st.markdown(
                '<div class="conclusion-box" style="border-left-color:#22c55e;"><div style="font-size:12px; color:#4ade80; font-weight:700; margin-bottom:4px;">💡 한눈에 보기</div>'
                + "".join(f'<div style="margin-top:{6 if n else 0}px;">{md_bold_to_html(t)}</div>' for n, t in enumerate(glance)) + "</div>",
                unsafe_allow_html=True,
            )
        if any(s in AI_SUPPLIERS or s in AI_SPENDERS for s in earn_syms):
            chain = ai_money_chain()
            if chain:
                st.markdown(chain_card_html("AI 돈줄 점검", chain["state"], chain["checks"], [chain["say"], chain["lease"], chain["plan"]], chain["foot"]), unsafe_allow_html=True)
        holders = ant_holders_md()
        if holders:
            with st.expander("🧩 앤트로픽 지분을 가진 상장사", expanded=False):
                st.markdown(holders)
                st.caption("주식 수는 앤트로픽 최종 투자설명서(2026년 11월)에 적힌 값입니다. '이상'은 그 전에 산 주식 수가 공개되지 않은 회사입니다. 평가손익은 순이익에 섞이고 영업이익에는 들어가지 않습니다. TSMC도 약 0.06억 주를 샀지만 미국 기준 분기 숫자를 내지 않아 실적 비교에서 뺐습니다.")
        for sym, data, a in results:
            day = EARN_NEXT.get(sym, {}).get("day", "")
            soon = bool(day) and -1 <= (date.fromisoformat(day) - datetime.now(US_TZ).date()).days <= 10  # 발표가 다가온 종목만 새 예상치를 묻는다
            line = report_line(next_report(sym, data, cal_dated, ask=soon))
            note = "".join(f'<div style="font-size:12px; color:#cbd5e1; margin-top:6px; line-height:1.5;">📌 {html.escape(n)}</div>' for n in a["notes"])
            core = core_line(sym, data)
            note += f'<div style="font-size:12px; color:#cbd5e1; margin-top:6px; line-height:1.5;">🧩 {html.escape(core)}</div>' if core else ""
            st.markdown(
                f'<div class="stock-card"><div class="stock-card-head"><div><span style="font-size:17px; font-weight:800;">{html.escape(sym)}</span> '
                f'<span style="font-size:13px; color:#cbd5e1; margin-left:4px;">{html.escape(data["name"])}</span></div>'
                f'<div style="font-size:12.5px; font-weight:700;">{a["verdict"]}{" · 사이클 주의" if sym in AI_MEMORY else ""}</div></div>{earnings_cells_html(a)}{note}'
                + (f'<div style="font-size:12px; color:#cbd5e1; margin-top:6px; line-height:1.5;">{html.escape(line)}</div>' if line else "")
                + f'<div style="font-size:11px; color:#94a3b8; margin-top:6px;">비교한 분기: {html.escape(quarter_kr(a["now"]))}</div></div>',
                unsafe_allow_html=True,
            )
        if waiting and sec_mail():
            st.caption(f"⏳ 새 분기 보고서를 기다리는 종목: {', '.join(waiting)}. SEC에 올라오면 하루 안에 자동으로 바뀝니다.")
        elif waiting:
            st.info(f"📅 새 분기 보고서가 나왔을 수 있는 종목: **{', '.join(waiting)}**. 아래 이메일 한 줄을 넣어 두면 자동으로 받아 옵니다.")
            show_sec_guide()
        if not earn_syms:
            st.info("관심종목에 개별 주식이 없습니다. 위 칸에 티커를 넣어 검색해 보세요.")
    elif pick in EARN_ETFS or pick.startswith("^") or "=" in pick:
        st.info(f"ℹ️ **{pick}**: 여러 종목을 묶은 ETF나 지수라 실적이 없습니다. 개별 주식 티커를 넣어 주세요.")
    else:
        force_sec = bool(st.session_state.pop("earn_force", False))
        with st.spinner(f"{pick} 실적을 불러오는 중..."):
            data, why = get_earnings(pick, force=force_sec)
        if data:
            a = analyze_earnings(data, pick)
            now_q = a["now"]
            st.markdown(
                f'<div class="stock-card"><div class="stock-card-head"><div><span style="font-size:20px; font-weight:800;">{html.escape(pick)}</span> '
                f'<span style="font-size:14px; color:#cbd5e1; margin-left:6px;">{html.escape(data["name"])}</span></div>'
                f'<div style="font-size:13.5px; font-weight:700;">{a["verdict"]}{" · 사이클 주의" if pick in AI_MEMORY else ""}</div></div>'
                f'<div style="font-size:12px; color:#cbd5e1; margin-bottom:8px;">{html.escape(quarter_kr(now_q))}</div>'
                f'{earnings_cells_html(a)}</div>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div class="conclusion-box" style="border-left-color:#22c55e;"><div style="font-size:12px; color:#4ade80; font-weight:700; margin-bottom:4px;">💡 {html.escape(pick)} 실적 3초 요약</div>'
                + "".join(f'<div style="margin-top:{8 if n else 0}px;">{md_bold_to_html(t)}</div>' for n, t in enumerate(earnings_summary(pick, data, a))) + "</div>",
                unsafe_allow_html=True,
            )
            core_card = core_card_html(pick, data)
            if core_card:
                st.markdown(core_card, unsafe_allow_html=True)
            fcf_card = fcf_card_html(data)
            if fcf_card:
                st.markdown(fcf_card, unsafe_allow_html=True)
            with st.spinner("다음 실적 자료를 확인하는 중..."):
                rep = next_report(pick, data, cal_dated, ask=True)
            if rep:
                st.markdown(report_card_html(rep, data), unsafe_allow_html=True)
            if pick in AI_SUPPLIERS:
                chain = ai_money_chain()
                if chain:
                    st.markdown(chain_card_html(
                        "고객 돈줄 점검", chain["state"], chain["checks"],
                        [AI_SUPPLIERS[pick] or "빅테크 AI 투자에 납품하는 회사로 분류했습니다. 고객 비중은 저장된 자료가 없습니다.", chain["say"]],
                        chain["foot"],
                    ), unsafe_allow_html=True)
            elif pick in AI_SPENDERS:
                card = spender_card_html(pick, data)
                if card:
                    st.markdown(card, unsafe_allow_html=True)
                capex_card = capex_card_html(data, pick)
                if capex_card:
                    st.markdown(capex_card, unsafe_allow_html=True)
            st.plotly_chart(build_earnings_chart(data, a["by_ni"]), use_container_width=True, config={"displayModeBar": False})
            gaps = any(_days_between(o["end"], n["end"]) > 130 for n, o in zip(data["rows"], data["rows"][1:]))
            if a["once"] or gaps:
                st.caption(" ".join((["차트와 아래 표는 공시 그대로의 숫자라 일회성 비용이 들어 있습니다."] if a["once"] else []) + (["빈 칸은 따로 공시되지 않은 분기입니다."] if gaps else [])))

            eok = lambda v: "-" if v is None else f"{v / 100.0:,.1f}"
            with st.expander("📋 분기별 숫자 보기", expanded=False):
                st.dataframe(
                    pd.DataFrame([{
                        "분기 (끝난 달)": f"{r['label']} ({r['end'][2:4]}.{int(r['end'][5:7])})".strip(),
                        "매출(억$)": eok(r["rev"]),
                        "매출 증가": _pct_kr(_growth(r["rev"], (_year_ago(data["rows"], i) or {}).get("rev"))) if _year_ago(data["rows"], i) else "-",
                        "영업이익률": f"{r['oi'] / r['rev'] * 100:.1f}%" if r["oi"] is not None and r["rev"] else "-",
                        "남은 현금(억$)": eok(r["fcf"]),
                        "영업이익(억$)": eok(r["oi"]),
                        "순이익(억$)": eok(r["ni"]),
                        "EPS($)": "-" if r["eps"] is None else f"{r['eps']:.2f}",
                        "매출총이익률": f"{r['gp'] / r['rev'] * 100:.1f}%" if r["gp"] is not None and r["rev"] else "-",
                    } for i, r in enumerate(data["rows"])]),
                    use_container_width=True, hide_index=True,
                )
            src_txt = f"SEC 공시 ({data['filed']} 제출분)" if data["src"] == "sec" else f"회사 공시 숫자 ({EARN_BASE_DATE} 저장, {EARN_BASE.get(pick, {}).get('from', '영업이익은 SEC 원본, 나머지는 StockAnalysis 정리본')})"
            st.caption(f"자료: {src_txt} · 비교 기준은 1년 전 같은 분기" + (" · EPS는 반올림 때문에 0.01달러쯤 다를 수 있습니다" if data["src"] == "base" else ""))
            if data.get("fin"):
                st.caption("ℹ️ 은행·보험사는 현금흐름과 외상값의 뜻이 일반 회사와 달라 비교에서 뺐습니다.")
            if earnings_age(data) > 300:
                st.warning(f"마지막 분기 보고서가 {now_q['end']} 것입니다. 합병됐거나 상장이 없어진 회사일 수 있습니다.")
            if why == "no_email":
                st.info("📅 새 분기 보고서가 나왔을 수 있습니다. 아래 이메일 한 줄을 넣어 두면 자동으로 새 숫자를 받아 옵니다.")
            elif why in ("blocked", "error"):
                st.caption("⚠️ 방금 SEC에서 새 숫자를 받지 못해 전에 받은 값을 보여 줍니다.")
            elif why == "none":
                st.caption("ℹ️ SEC 목록에 아직 이 종목의 분기 보고서가 없어 저장값을 보여 줍니다.")
        elif why == "none":
            st.warning(f"**{pick}**: SEC 목록에 없는 티커입니다. ETF이거나 상장한 지 얼마 안 된 회사일 수 있으니 티커를 다시 확인해 주세요.")
        elif why == "foreign":
            st.warning(f"**{pick}**: SEC에 분기 숫자를 미국 기준으로 내지 않는 회사라 분석할 수 없습니다 (TSM, ASML 같은 해외 기업).")
        elif why == "blocked":
            st.error("⛔ SEC가 지금 요청을 막고 있습니다. 10분쯤 뒤 다시 검색해 주세요.")
        elif why == "error":
            st.error("⛔ SEC에서 자료를 받지 못했습니다. 1분쯤 뒤 다시 검색해 주세요.")

        if why == "no_email":
            show_sec_guide()
        if data and sec_mail() and st.button("🔄 SEC에서 새로 받기", use_container_width=True):
            st.session_state.earn_force = True
            st.rerun()

    with st.expander("📖 실적 읽는 법 · 한계", expanded=False):
        st.markdown(
            """
            - **📦 매출:** 1년 전보다 늘면 🟢, 늘었지만 속도가 크게 느려지면 🟡, 줄면 🔴
            - **⚙️ 영업이익률:** 100달러를 팔아 본업에서 몇 달러를 남겼는지입니다. 1년 전보다 1%p 이상 오르면 🟢, 1%p 이상 내리면 🔴
            - **💵 영업이익:** 본업으로 번 돈입니다. 5% 이상 늘면 🟢, 5% 이상 줄면 🔴. 투자 평가손익이 섞이는 순이익보다 본업을 잘 보여 줍니다. 버핏도 2020년 주주 서한에서 영업이익이 가장 중요하다고 썼습니다. 영업이익을 따로 내지 않는 회사는 순이익으로 봅니다.
            - **🧩 투자 지분 제외:** 구글·아마존·마이크로소프트·엔비디아·AMD·브로드컴·마이크론·세일즈포스·줌은 앤트로픽 같은 투자 지분의 평가손익이 순이익에 섞입니다. 영업이익에 그 분기 실제 세율을 적용해 본업 순이익을 어림한 값과 나란히 보여 줍니다. 구글 현금은 스페이스X 주식을 빼고 비교합니다.
            - **🏦 남은 현금:** 번 현금에서 설비투자를 뺀 돈입니다. 마이너스면 🔴, 1년 전보다 10% 넘게 줄면 🟡. 종목을 고르면 금융리스 원금 상환이나 주식 보상까지 뺀 값도 볼 수 있습니다. 공시에서 그 숫자를 찾지 못한 회사는 줄이 나오지 않습니다
            - **🧾 외상값 회수 기간:** 물건을 팔고 돈을 받기까지 걸리는 날짜입니다. 1년 전보다 10일 넘게 길어지면 🔴 (자료가 있는 종목만)
            - **종합 판정:** 🟢 수에서 🔴 수를 뺀 값이 3 이상(항목이 3개뿐이면 2 이상)이면 좋아지는 실적, −1 이하면 나빠지는 신호, 그 사이는 엇갈림입니다.

            **📅 다음 실적**
            - 시장 예상(컨센서스)은 야후가 모은 증권사 평균이고, 가이던스는 회사가 직접 밝힌 전망입니다. 늘 가이던스를 넘겨 온 회사는 시장 예상만 맞춰도 실망할 수 있어, 그동안 얼마나 넘겼는지도 같이 보여 줍니다 (기록이 있는 종목만).
            - 가이던스는 등록 종목과 MU·MSFT의 것을 2026-12-25에 저장해 두었고, 다음 실적이 나오면 화면에서 사라집니다. 그 뒤와 검색한 종목은 SEC에 올라온 발표문에서 매출 전망을 자동으로 읽습니다 (Secrets에 SEC 이메일이 있을 때). 문장이 특이하면 못 읽을 수 있어 발표문 링크를 같이 둡니다.

            **🔗 AI 돈줄**
            - 빅테크의 설비투자가 엔비디아·아리스타·마이크론 같은 납품 회사의 매출이 됩니다. 그래서 투자 속도, 번 돈으로 되는지, 빌린 돈과 쌓아 둔 현금, 빌리는 값을 차례로 봅니다.
            - **설비투자 ÷ 영업현금흐름:** 100%를 넘으면 본업으로 번 현금보다 투자에 더 썼다는 뜻입니다. 모자란 돈은 빌리거나 쌓아 둔 현금으로 채웁니다.
            - **리스 포함 설비투자:** 현금으로 산 설비에 그 분기 새로 시작한 금융리스를 더한 어림값입니다. 투자를 크게 하는 회사를 고르면 나옵니다. 메타는 분기 보고서에 새 리스 금액을 싣지 않아, 회사가 발표하는 기준대로 갚은 리스 원금을 더한 값을 대신 보여 줍니다. 그래서 4곳 합계는 내지 않습니다.
            - **엔비디아와 빅테크 투자:** 엔비디아의 1년 매출은 2025년 여름부터 네 곳 설비투자의 57–59% 크기를 유지했습니다. 마이크론은 증가율이 같이 오르내렸습니다(2012년 이후 상관 0.61). 투자를 1–2분기 앞당겨 견줘도 더 잘 맞지 않아, 투자액이 다음 실적을 미리 알려 주지는 않습니다. 그래서 종목 판정에는 넣지 않았습니다.
            - **빌린 돈:** 부채비율 대신 장기 차입금을 봅니다. 구글은 1년 새 장기 차입금이 5.8배가 됐는데 부채비율은 39%에서 48%로만 바뀌었습니다. 리스, 구매 약정, 별도 회사를 통한 빚은 여기에 들어 있지 않아 실제 부담은 더 큽니다.
            - **빌리는 값:** 빅테크 쪽은 우량채 스프레드로, 신용이 약한 AI 클라우드 회사 쪽은 하이일드·CCC 스프레드로 봅니다. 하이일드·CCC 기준은 브리핑 탭과 같습니다.
            - 신호등 기준(설비투자 비율 70%·100%, 차입금 1.2배·1.5배, 우량채 스프레드 1.2%·1.5%)은 어림으로 정한 값입니다.

            **한계**
            - 숫자만 보고 정한 자동 판정입니다. 일회성 비용은 메타·구글·아마존의 큰 것만 빼 두었고, 검색한 종목은 스스로 걸러 내지 못합니다. 종합 판정은 지나간 실적만 봅니다.
            - 미국 회사는 4분기 보고서를 따로 내지 않아, 4분기는 연간에서 앞 세 분기를 뺀 값입니다.
            - 실적이 좋다고 주가가 오르는 것은 아닙니다. 이 판정이 주가를 맞히는지는 시험하지 않았습니다.
            - 분기 보고서는 실적 발표보다 며칠에서 몇 주 늦게 SEC에 올라올 수 있습니다.
            """
        )
    n_ask = _market_store()["count"]
    st.caption(f"🔧 진단: {APP_VERSION} · SEC {'쉬는 중(' + kst_text(_resting('sec'), '%H:%M') + '까지)' if _resting('sec') else ('이메일 있음' if sec_mail() else '이메일 없음')} · 서버 켠 뒤 물은 횟수 SEC {n_ask['sec']} / 야후 {n_ask['yahoo']}")


# ==================== MENU 5: 주요 일정 (구글 시트 연동 지원) ====================
elif menu == "📅 주요일정":
    st.markdown(
        f'<div class="meta-strip">'
        f'📅 <b>모든 날짜와 시각은 한국시간</b>입니다 (서머타임 자동 반영 · 지금 {html.escape(now_kst_str)})<br>'
        f'🔄 <b>일정 소스:</b> {html.escape(cal_source_label)} &nbsp;|&nbsp; 실적일은 회사 확정 전 예상일'
        f'</div>',
        unsafe_allow_html=True,
    )

    changes = (load_auto_calendar() or {}).get("log") or []
    if changes:
        with st.expander("🔄 최근 자동으로 고친 일정", expanded=False):
            st.caption("매일 두 번 AI가 뉴스를 확인해 고친 내용입니다. 틀릴 수 있으니 중요한 일정은 출처를 눌러 확인하세요.")
            st.markdown("".join(f'<div style="font-size:12.5px; line-height:1.6; margin-bottom:4px;"><span style="color:#94a3b8;">{html.escape(c["at"])}</span> {html.escape(c["text"])}</div>' for c in changes[:12]), unsafe_allow_html=True)

    st.markdown("**분류 필터**")
    f1, f2, f3, f4 = st.columns(4)
    c_macro = f1.checkbox("금리·물가", value=True)
    c_earn = f2.checkbox("락업·실적", value=True)
    c_pol = f3.checkbox("정책·이슈", value=True)
    c_exp = f4.checkbox("세금·만기", value=True)

    opt1, opt2 = st.columns(2)
    hide_past = opt1.checkbox("지난 일정 숨김", value=True)
    only_top = opt2.checkbox("🔴 최상 중요도만 보기", value=False)

    picked_cats = []
    if c_macro:
        picked_cats.append("금리·물가")
    if c_earn:
        picked_cats.append("락업·실적")
    if c_pol:
        picked_cats.append("정책·이슈")
    if c_exp:
        picked_cats.append("세금·만기")

    f_cal = [
        c for c in cal_rows
        if c["cat"] in picked_cats
        and (not hide_past or c["diff"] >= 0)
        and (not only_top or c["imp"].startswith("🔴"))
    ]

    past_macro = macro_results(cal_dated)
    if c_macro:
        with st.expander("📈 지난 주요 지표와 시장 반응", expanded=False):
            st.caption("그날 QQQ 종가 변화와 10년 금리입니다. 같은 날 다른 뉴스도 섞이므로 지표 하나 때문에 움직였다고 볼 수는 없습니다.")
            st.markdown(macro_results_html(past_macro), unsafe_allow_html=True)

    undated = [ev for ev in cal_undated if ev["cat"] in picked_cats and (not only_top or ev["imp"].startswith("🔴"))]
    if f_cal or undated:
        for ev in f_cal + [{**ev, "date": "날짜 미정", "dday": "D-?", "diff": 999} for ev in undated]:
            border_c = "#ef4444" if ev["imp"].startswith("🔴") else ("#f59e0b" if ev["imp"].startswith("🟠") else "#38bdf8")
            soon_tag = ' <span class="meta-badge-warn">임박</span>' if 0 <= ev["diff"] <= 14 else ""
            link_html = (
                f' · 출처: <a href="{html.escape(ev["url"])}" target="_blank" style="color:#7dd3fc; text-decoration:none;">{html.escape(ev["source"])} ↗</a>'
                if ev.get("url") else ""
            )
            hint = ""
            last = next((r for r in past_macro if ev.get("kind") == r["kind"] and r["date"] < ev["date"]), None)
            if last and ev["diff"] >= 0:
                hint = f'<div style="font-size:12.5px; color:#fde68a; line-height:1.5; margin-bottom:4px;">📈 지난번 {html.escape(last["title"])}: {html.escape(last["tone"] or last["out"])} → {html.escape(reaction_text(last))}</div>'
            if "실적" in ev["title"] and "해제" not in ev["title"] and ev["tickers"].strip() in EARN_BASE:
                sym = ev["tickers"].strip()
                rep = next_report(sym, get_earnings(sym, ask=False)[0], cal_dated)
                if rep and rep["rev"][0]:
                    bits = [f"시장 예상 매출 {usd_kr(rep['rev'][0])}" + (f" ({_pct_kr(rep['growth'])}{long_quarter(rep)})" if rep["growth"] is not None else "")]
                    if rep["eps"][0] is not None:
                        bits.append(f"EPS {usd_eps(rep['eps'][0])}")
                    if rep["guide"] and rep["guide"]["rev"]:
                        bits.append(f"회사 가이던스 매출 {usd_range(*rep['guide']['rev'])}")
                    hint = f'<div style="font-size:12.5px; color:#fde68a; line-height:1.5; margin-bottom:4px;">📊 {html.escape(" · ".join(bits))} ({rep["asof"]} 기준)</div>'
            st.markdown(
                f'<div class="cal-card" style="border-left:4px solid {border_c};">'
                f'<div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:6px; font-size:12px; color:#94a3b8; margin-bottom:4px;">'
                f'<span><b>{html.escape(ev["dday"])}</b> · {html.escape((ev["day_kr"] + (" " + ev["when"] if ev["when"] else " · 시각 미정")) if ev.get("day_kr") else ev["date"])} · {html.escape(ev["cat"])}{soon_tag}</span>'
                f'<span><b>{ev["imp"]}</b></span>'
                f'</div>'
                f'<div style="font-size:14.5px; font-weight:700; margin-bottom:4px;">{html.escape(ev["title"])}</div>'
                f'<div style="font-size:12.5px; color:#cbd5e1; line-height:1.5; margin-bottom:4px;">👉 {html.escape(ev["check"])}</div>{hint}'
                f'<div style="font-size:11.5px; color:#94a3b8;">관련 종목: <b>{html.escape(ev["tickers"])}</b>{link_html}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )

        with st.expander("📋 PC·태블릿용 일정 전체 표 보기", expanded=False):
            st.dataframe(
                pd.DataFrame([
                    {"D-Day": c["dday"], "날짜(한국)": c["date"], "시각(한국)": c["when"] or "미정", "중요도": c["imp"], "분류": c["cat"], "일정": c["title"], "관련 종목": c["tickers"], "출처": c["source"]}
                    for c in f_cal
                ] + [
                    {"D-Day": "미정", "날짜(한국)": "날짜 미정", "시각(한국)": "미정", "중요도": c["imp"], "분류": c["cat"], "일정": c["title"], "관련 종목": c["tickers"], "출처": c["source"]}
                    for c in undated
                ]),
                use_container_width=True, hide_index=True,
            )
    else:
        st.info("선택한 조건에 맞는 일정이 없습니다.")


# ==================== 옵션 업데이트: 화면을 먼저 보여 준 뒤에 받고, 끝나면 화면을 다시 그린다 ====================
if menu not in ("📅 주요일정", "📊 실적"):
    if st.session_state.do_scan:
        st.session_state.do_scan = False
        opts = _market_store()["opt"]
        targets = [s for s in dict.fromkeys(["QQQ"] + watch_tickers) if isinstance(price_map.get(s), dict) and entry_state(opts.get(s)) != "live"]
        update_options(targets, price_map, "retry", update_slot, "관심종목 옵션을 다시 받는 중입니다")
        left = sum(entry_state(opts.get(s)) != "live" for s in targets)
        if not left:
            st.session_state.scan_note = "✅ 야후에서 모두 새로 받았습니다."
        elif _resting("yahoo_opt"):
            st.session_state.scan_note = f"ℹ️ 야후가 옵션을 막고 있어 {left}종목은 그대로입니다. {kst_text(_resting('yahoo_opt'), '%H:%M')} 이후에 다시 눌러 주세요."
        else:
            st.session_state.scan_note = f"ℹ️ {left}종목은 야후에 쓸 만한 옵션 값이 없어 그대로입니다."
        st.rerun()
    due = options_due(watch_tickers, price_map)
    if due:
        due.sort(key=lambda s: not (menu == "🔍 종목검색" and s == st.session_state.active_ticker))  # 지금 보고 있는 종목부터
        update_options(due, price_map, "need", update_slot, "업데이트 시각이 지나 관심종목 옵션을 자동으로 새로 받는 중입니다")
        st.rerun()
    again = occ_retry_due(watch_tickers, price_map)
    if again:
        update_options(again, price_map, "again", update_slot, "OCC로 받은 종목을 야후에서 다시 받아 보는 중입니다")
        if any(entry_state(_market_store()["opt"].get(s)) == "live" for s in again):
            st.rerun()
