from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import time
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

st.set_page_config(
    page_title="미국주식 쉬운 가격 지도 v5.2",
    page_icon="🗺️",
    layout="centered",
)

KST = timezone(timedelta(hours=9))
CORE_TICKERS = ["QQQ", "GOOGL", "ANT", "SPCX", "PLTR", "ANET", "NVDA", "AMZN", "META"]

# 야후 옵션 일시 지연 시에도 화면이 비지 않도록 최근 검증 기준값 내장
BASELINE_CHANNELS = {
    "QQQ":   {"spot": 680.84, "s_fl": 670.0, "s_ce": 680.0, "l_fl": 600.0, "l_ce": 700.0, "al": 673.0, "center": 667.0, "oi_pc": 1.21, "iv": 17.7, "em_s": 1.8, "em_l": 3.2},
    "GOOGL": {"spot": 292.95, "s_fl": 275.0, "s_ce": 300.0, "l_fl": 250.0, "l_ce": 306.0, "al": 274.3, "center": 285.0, "oi_pc": 0.70, "iv": 30.7, "em_s": 2.7, "em_l": 5.7},
    "ANT":   {"spot": 157.08, "s_fl": 140.0, "s_ce": 160.0, "l_fl": 100.0, "l_ce": 175.0, "al": 140.0, "center": 125.0, "oi_pc": 1.22, "iv": 71.6, "em_s": 7.0, "em_l": 14.1},
    "SPCX":  {"spot": 155.18, "s_fl": 145.0, "s_ce": 160.0, "l_fl": 135.0, "l_ce": 166.0, "al": 146.6, "center": 145.0, "oi_pc": 0.90, "iv": 42.7, "em_s": 3.6, "em_l": 7.1},
    "PLTR":  {"spot": 208.16, "s_fl": 200.0, "s_ce": 210.0, "l_fl": 150.0, "l_ce": 225.0, "al": 181.6, "center": 180.0, "oi_pc": 0.94, "iv": 38.6, "em_s": 3.1, "em_l": 7.1},
    "ANET":  {"spot": 234.58, "s_fl": 220.0, "s_ce": 240.0, "l_fl": 165.0, "l_ce": 255.0, "al": 175.9, "center": 150.0, "oi_pc": 0.98, "iv": 49.8, "em_s": 4.5, "em_l": 9.6},
    "NVDA":  {"spot": 141.86, "s_fl": 135.0, "s_ce": 140.0, "l_fl": 120.0, "l_ce": 155.0, "al": 134.0, "center": 155.0, "oi_pc": 0.73, "iv": 45.7, "em_s": 4.0, "em_l": 8.6},
    "AMZN":  {"spot": 274.25, "s_fl": 260.0, "s_ce": 275.0, "l_fl": 230.0, "l_ce": 288.0, "al": 240.0, "center": 250.0, "oi_pc": 0.58, "iv": 28.4, "em_s": 2.9, "em_l": 5.4},
    "META":  {"spot": 736.93, "s_fl": 700.0, "s_ce": 750.0, "l_fl": 500.0, "l_ce": 766.0, "al": 601.2, "center": 665.0, "oi_pc": 0.70, "iv": 30.7, "em_s": 3.0, "em_l": 5.0},
}

TARGET_PLANS = {
    "GOOGL": {"t1": 293.0, "q1": 150, "t2": 300.0, "q2": 150, "note": "단일 비중 축소 1순위"},
    "ANT": {"t1": 158.0, "q1": 100, "t2": 164.0, "q2": 80, "note": "1/5 락업 전 원금 100% 회수"},
    "SPCX": {"t1": 156.0, "q1": 50, "t2": 160.0, "q2": 50, "note": "$160 천장 절반 축소"},
    "PLTR": {"t1": 210.0, "q1": 50, "t2": 220.0, "q2": 50, "note": "2월 실적 전 변동성 유의"},
    "ANET": {"t1": 237.5, "q1": 40, "t2": 250.0, "q2": 30, "note": "거래량 얇음 ($220 지지선 체크)"},
    "AMZN": {"t1": 276.0, "q1": 50, "t2": 285.0, "q2": 50, "note": "$275 천장 소량 익절"},
    "META": {"t1": 748.0, "q1": 20, "t2": None, "q2": 0, "note": "하방 방어력 최상, 코어 유지"},
    "NVDA": {"t1": None, "q1": 0, "t2": 152.5, "q2": 50, "note": "코어 유지 ($134 주의선 감시)"},
}

MACRO_SPECS = [
    {"key": "VIX", "label": "공포지수(VIX)", "tickers": ["^VIX"], "warn": 20.0, "danger": 25.0, "fmt": "{:.1f}", "scale_10y": False},
    {"key": "US10Y", "label": "미국 10년 금리", "tickers": ["^TNX"], "warn": 4.80, "danger": 5.00, "fmt": "{:.2f}%", "scale_10y": True},
    {"key": "DXY", "label": "달러 강세(DXY)", "tickers": ["DX-Y.NYB", "DX=F"], "warn": 104.0, "danger": 106.0, "fmt": "{:.1f}", "scale_10y": False},
    {"key": "BRENT", "label": "국제유가(브렌트)", "tickers": ["BZ=F", "CL=F"], "warn": 85.0, "danger": 90.0, "fmt": "${:.1f}", "scale_10y": False},
]

INDEX_SPECS = [
    {"key": "SPX", "label": "S&P 500", "tickers": ["^GSPC", "SPY"], "fmt": "{:,.2f}"},
    {"key": "NDX", "label": "나스닥", "tickers": ["^IXIC", "QQQ"], "fmt": "{:,.2f}"},
    {"key": "DJI", "label": "다우존스", "tickers": ["^DJI", "DIA"], "fmt": "{:,.2f}"},
    {"key": "RUT", "label": "러셀2000", "tickers": ["^RUT", "IWM"], "fmt": "{:,.2f}"},
    {"key": "SOX", "label": "반도체(SOX)", "tickers": ["^SOX", "SOXX"], "fmt": "{:,.2f}"},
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

EVENT_CALENDAR = [
    {"date": "2026-12-28", "cat": "정책·이슈", "imp": "🔴 최상", "title": "미국 재개장(거래량 정상화) · 싱가포르 메가스피드 기소", "tickers": "NVDA, QQQ", "check": "연휴 후 거래량 복귀 속 반도체 2차 약세 여부 및 $140·$134 방어 체크"},
    {"date": "2026-12-29", "cat": "세금·만기", "imp": "🟠 상", "title": "미국 국채 입찰(12/29–30) · 한국 2026년 미국주식 결제 마감", "tickers": "10년 금리, 전 종목", "check": "국채 입찰 수요 부진 시 10년물 5%대 추가 상승 주의"},
    {"date": "2026-12-31", "cat": "금리·물가", "imp": "🔴 최상", "title": "12월 FOMC 회의록 공개 (한국 12/31 04:00 KST)", "tickers": "QQQ, 전 종목", "check": "내년 3회 인상을 찍은 위원 8명의 논리와 매파 강도 확인"},
    {"date": "2027-01-02", "cat": "정책·이슈", "imp": "🔴 최상", "title": "트럼프 대중 칩법안(S.6088) 서명 기한", "tickers": "NVDA, 반도체", "check": "서명 발효 시 중국 희토류 보복 공식화 여부 즉시 확인"},
    {"date": "2027-01-04", "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽 1차 락업 직전 마지막 거래일", "tickers": "ANT", "check": "락업 해제 전 단기 급등분 분할 익절 마감 시점"},
    {"date": "2027-01-05", "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 1차 보호예수 해제 (3.03억 주)", "tickers": "ANT", "check": "대규모 매물 출회 가능성 — 단기 바닥($140) 지지 여부 확인"},
    {"date": "2027-01-08", "cat": "금리·물가", "imp": "🔴 최상", "title": "[핵심 주] 미국 12월 고용 발표 / 텍사스 주의회 개원", "tickers": "QQQ, 전 종목", "check": "고용 둔화 여부 + 텍사스 AI 데이터센터 전력 규제안 체크"},
    {"date": "2027-01-10", "cat": "정책·이슈", "imp": "🔴 최상", "title": "[핵심 주] 중국 희토류 수출통제 유예 기존 만료일", "tickers": "NVDA, 반도체", "check": "미·중 휴전 연장에도 희토류 유예 새 고시 여부 필수 확인"},
    {"date": "2027-01-13", "cat": "금리·물가", "imp": "🔴 최상", "title": "[핵심 주] 미국 12월 소비자물가(CPI) 발표", "tickers": "QQQ, 10년 금리", "check": "연초 가격 인상으로 물가가 다시 튀는지 확인 (1월 최대 변수)"},
    {"date": "2027-01-14", "cat": "금리·물가", "imp": "🟠 상", "title": "[핵심 주] 연준 단기채 매입(RMP) 1차 종료 / 한은 금통위", "tickers": "QQQ, 원/달러", "check": "연준 유동성 공급 연장 여부 및 한국 기준금리 결정"},
    {"date": "2027-01-15", "cat": "세금·만기", "imp": "🔴 최상", "title": "1월 정기 옵션 만기일 (큰손 풋 집중)", "tickers": "QQQ, NVDA, GOOGL, ANT", "check": "1월 중순 하락 보험 물량이 몰린 날 — 만기 전후 흔들림 주의"},
    {"date": "2027-01-19", "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 2차 보호예수 해제 (3.53억 주)", "tickers": "ANT", "check": "1월 하순 추가 매물 소화 및 바닥 다지기 여부 확인"},
    {"date": "2027-01-22", "cat": "락업·실적", "imp": "🟠 상", "title": "스페이스X(SPCX) 실적(예정) / 미국 관세 청문회", "tickers": "SPCX, QQQ", "check": "SPCX 설비투자 부담 및 의회 스타링크 조사 이슈 확인"},
    {"date": "2027-01-27", "cat": "금리·물가", "imp": "🔴 최상", "title": "미국 1월 FOMC 기준금리 결정", "tickers": "QQQ, 전 종목", "check": "추가 인상(선물 80%대 반영) vs 동결 · 3월 추가 인상 시사 여부"},
    {"date": "2027-01-28", "cat": "금리·물가", "imp": "🟠 상", "title": "미국 12월 PCE 물가 발표", "tickers": "QQQ, 10년 금리", "check": "11월(3.8% / 근원 3.4%) 대비 둔화 여부"},
    {"date": "2027-02-01", "cat": "락업·실적", "imp": "🔴 최상", "title": "팔란티어(PLTR) 4분기 실적 발표 (예정)", "tickers": "PLTR", "check": "실적 전후 ±15% 큰 변동성 예고 — 중장기 지지선($180대) 관찰"},
    {"date": "2027-02-02", "cat": "락업·실적", "imp": "🟠 상", "title": "앤트로픽(ANT) 3차 보호예수 해제 (3.53억 주)", "tickers": "ANT", "check": "3차례 락업 물량 소화 완료 구간"},
    {"date": "2027-02-04", "cat": "락업·실적", "imp": "🔴 최상", "title": "빅테크 4분기 실적 시즌 (구글·아마존·메타·엔비디아)", "tickers": "GOOGL, AMZN, META, NVDA, ANET", "check": "2027년 AI 투자(CapEx)·현금흐름 복귀·NVDA DSO(64일) 개선 확인"},
    {"date": "2027-02-15", "cat": "정책·이슈", "imp": "🟠 상", "title": "해외 데이터센터 대중국 라이선스 마감", "tickers": "NVDA, ANET", "check": "해외 AI 칩 우회 규제 강도 확인"},
    {"date": "2027-03-19", "cat": "세금·만기", "imp": "🟠 상", "title": "1분기 대형 옵션 만기 (네 마녀의 날)", "tickers": "QQQ, ANT", "check": "QQQ $670 대형 하락 보험 만기 — 1분기 변동성 마무리 구간"},
    {"date": "2027-07-10", "cat": "정책·이슈", "imp": "🟡 중", "title": "미·중 무역 휴전 6개월 연장 만료", "tickers": "NVDA, QQQ", "check": "부산 합의 연장 기한 (단, 희토류 유예 및 칩법안 변수 상시 주의)"},
]


# ==================== 안전한 1회 일괄 가격·이평선 조회 ====================
def _extract_close_series(raw_df: pd.DataFrame, sym: str) -> pd.Series:
    if raw_df is None or raw_df.empty:
        return pd.Series(dtype=float)
    try:
        if isinstance(raw_df.columns, pd.MultiIndex):
            lvl0 = raw_df.columns.get_level_values(0)
            if sym in lvl0:
                sub = raw_df[sym]
                if isinstance(sub, pd.DataFrame) and "Close" in sub.columns:
                    return pd.to_numeric(sub["Close"], errors="coerce").dropna()
            if "Close" in lvl0:
                sub = raw_df["Close"]
                if isinstance(sub, pd.DataFrame) and sym in sub.columns:
                    return pd.to_numeric(sub[sym], errors="coerce").dropna()
        elif "Close" in raw_df.columns:
            return pd.to_numeric(raw_df["Close"], errors="coerce").dropna()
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


@st.cache_data(ttl=300, show_spinner=False)
def fetch_all_market_prices() -> dict:
    """9종목 + 거시 4종 + 5대 지수 + 11개 섹터 ETF를 1회 배치 요청(1년치)으로 안전 수집"""
    symbols = list(dict.fromkeys(
        CORE_TICKERS
        + [t for s in MACRO_SPECS for t in s["tickers"]]
        + [t for s in INDEX_SPECS for t in s["tickers"]]
        + list(SECTOR_ETFS.keys())
        + ["HYG"]
    ))
    out = {}
    try:
        raw = yf.download(
            symbols,
            period="1y",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=False,
        )
        for sym in symbols:
            closes = _extract_close_series(raw, sym)
            if len(closes) >= 1:
                spot = float(closes.iloc[-1])
                prev = float(closes.iloc[-2]) if len(closes) >= 2 else spot
                chg_pct = ((spot - prev) / prev * 100.0) if prev else 0.0
                sma20 = float(closes.tail(20).mean()) if len(closes) >= 20 else None
                sma50 = float(closes.tail(50).mean()) if len(closes) >= 50 else None
                sma200 = float(closes.tail(200).mean()) if len(closes) >= 200 else None
                prev_sma50 = float(closes.iloc[:-1].tail(50).mean()) if len(closes) >= 51 else None
                prev_sma200 = float(closes.iloc[:-1].tail(200).mean()) if len(closes) >= 201 else None

                # 10년물 5% 이상 연속 거래일 계산용
                over5_streak = 0
                if sym == "^TNX":
                    scaled = closes / 10.0 if spot > 20.0 else closes
                    for v in reversed(scaled.values):
                        if v >= 5.0:
                            over5_streak += 1
                        else:
                            break

                out[sym] = {
                    "spot": spot,
                    "prev": prev,
                    "chg_pct": chg_pct,
                    "hv20": compute_hv20(closes),
                    "sma20": sma20,
                    "sma50": sma50,
                    "sma200": sma200,
                    "prev_sma50": prev_sma50,
                    "prev_sma200": prev_sma200,
                    "over5_streak": over5_streak,
                    "last_date": str(closes.index[-1].date()),
                }
    except Exception:
        pass
    return out


def parse_macro_from_batch(price_map: dict) -> list[dict]:
    res = []
    for spec in MACRO_SPECS:
        found = None
        for sym in spec["tickers"]:
            if sym in price_map:
                found = price_map[sym]
                break
        if not found:
            res.append({"key": spec["key"], "label": spec["label"], "ok": False, "status": "⚪ 대기", "level": 0})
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
            "key": spec["key"], "label": spec["label"], "ok": True,
            "val": val, "val_str": spec["fmt"].format(val),
            "chg_pct": chg_pct, "status": status, "level": level,
            "over5_streak": found.get("over5_streak", 0),
        })
    return res


def parse_indices_from_batch(price_map: dict) -> list[dict]:
    res = []
    for spec in INDEX_SPECS:
        found, used_sym = None, None
        for sym in spec["tickers"]:
            if sym in price_map:
                found, used_sym = price_map[sym], sym
                break
        if not found:
            res.append({"key": spec["key"], "label": spec["label"], "ok": False})
            continue
        res.append({
            "key": spec["key"], "label": spec["label"], "symbol": used_sym, "ok": True,
            "val": found["spot"], "val_str": spec["fmt"].format(found["spot"]),
            "chg_pct": found["chg_pct"], "last_date": found["last_date"],
            "sma50": found["sma50"], "sma200": found["sma200"],
            "prev": found["prev"], "prev_sma50": found["prev_sma50"], "prev_sma200": found["prev_sma200"],
        })
    return res


def parse_sectors_from_batch(price_map: dict) -> list[dict]:
    rows = []
    for etf, name in SECTOR_ETFS.items():
        if etf in price_map:
            rows.append({"etf": etf, "name": name, "chg_pct": price_map[etf]["chg_pct"]})
    rows.sort(key=lambda x: x["chg_pct"], reverse=True)
    return rows


def trend_position(p: dict | None) -> tuple[str, str]:
    """50일선·200일선 기준 추세 판정 (신규 상장주는 20일선 대체)"""
    if not p:
        return "⚪ 확인불가", "unknown"
    sp, s50, s200, s20 = p["spot"], p.get("sma50"), p.get("sma200"), p.get("sma20")
    if s50 is not None and s200 is not None:
        if sp >= s50 and sp >= s200:
            return "🟢 전 이평선 위 (강세)", "above_all"
        if sp < s50 and sp < s200:
            return "🔴 50·200일선 아래 (약세)", "below_all"
        return "🟡 50·200일선 사이 (혼조)", "between"
    if s20 is not None:
        return ("🟢 단기 추세 위 (20일선↑)", "above_all") if sp >= s20 else ("🟠 단기 추세 아래 (20일선↓)", "below_all")
    return "⚪ 단기 데이터 부족", "unknown"


# ==================== 그날 장 자동 분석 요약 엔진 (핵심 신규) ====================
def generate_daily_analysis(
    indices: list[dict],
    macros: list[dict],
    sectors: list[dict],
    core_data: dict,
    price_map: dict,
    cal_rows: list[dict],
    user_headline: str = "",
) -> dict:
    idx_map = {x["key"]: x for x in indices if x.get("ok")}
    mac_map = {m["key"]: m for m in macros if m.get("ok")}

    spx = idx_map.get("SPX")
    sox = idx_map.get("SOX")
    rut = idx_map.get("RUT")
    us10y = mac_map.get("US10Y")
    vix = mac_map.get("VIX")
    brent = mac_map.get("BRENT")
    dxy = mac_map.get("DXY")

    q_spot, q_chg, _, q_s, q_l = core_data["QQQ"]
    q_al = q_s["alert_line"] or q_l["alert_line"]
    q_p = price_map.get("QQQ")
    q_sma200 = q_p["sma200"] if q_p else None

    # 1) 11개 섹터 브레드스
    up_sec = [s for s in sectors if s["chg_pct"] > 0]
    dn_sec = [s for s in sectors if s["chg_pct"] < 0]
    lead_sec = ", ".join([f"{s['name']}({s['chg_pct']:+.1f}%)" for s in sectors[:3]]) if sectors else "확인 중"
    lag_sec = ", ".join([f"{s['name']}({s['chg_pct']:+.1f}%)" for s in sectors[-2:]]) if len(sectors) >= 2 else "확인 중"

    # 2) S&P 500 추세 & 돌파 감지
    spx_chg = spx["chg_pct"] if spx else 0.0
    sox_chg = sox["chg_pct"] if sox else 0.0
    spx_note = ""
    if spx and spx["sma50"] and spx["sma200"]:
        rec_50 = spx["prev_sma50"] and spx["prev"] < spx["prev_sma50"] and spx["val"] >= spx["sma50"]
        rec_200 = spx["prev_sma200"] and spx["prev"] < spx["prev_sma200"] and spx["val"] >= spx["sma200"]
        if rec_50 and rec_200:
            spx_note = "S&P 500이 50일선·200일선을 동시에 회복"
        elif spx["val"] >= spx["sma50"] and spx["val"] >= spx["sma200"]:
            spx_note = "S&P 500이 50일선·200일선 위를 유지"
        elif spx["val"] < spx["sma50"] and spx["val"] < spx["sma200"]:
            spx_note = "S&P 500이 50일선·200일선 아래에 머물러"
        else:
            spx_note = "S&P 500이 50일선·200일선 사이에서 방향을 탐색"
    else:
        spx_note = f"S&P 500이 {spx_chg:+.2f}% 마감"

    # 3) 핵심 엇박자(다이버전스) 자동 감지
    divergences = []
    semi_div = False
    if spx and sox:
        if spx_chg > 0.2 and sox_chg < -0.2:
            semi_div = True
            divergences.append(f"지수는 올랐는데(S&P {spx_chg:+.2f}%) 반도체(SOX {sox_chg:+.2f}%)만 하락하는 엇박자 발생")
        elif spx_chg - sox_chg >= 1.2:
            semi_div = True
            divergences.append(f"지수 대비 반도체(SOX {sox_chg:+.2f}%)의 상대 약세 뚜렷")
        elif sox_chg - spx_chg >= 1.5 and sox_chg > 0:
            divergences.append(f"반도체(SOX {sox_chg:+.2f}%)가 지수 상승을 강하게 선도")

    rate_vix_div = False
    if vix and us10y and vix["val"] < 18.0 and us10y["val"] >= 4.90:
        rate_vix_div = True
        streak_txt = f" ({us10y['over5_streak']}거래일 연속 5%↑)" if us10y.get("over5_streak", 0) >= 2 else ""
        divergences.append(f"공포지수(VIX {vix['val']:.1f})는 차분하지만 미국 10년물 금리가 {us10y['val']:.2f}%{streak_txt}로 높아 금리 부담 지속")

    if q_l["oi_pc"] >= 1.15 and q_chg > 0:
        divergences.append(f"QQQ 주가는 올랐지만 큰손 누적 하락 보험(P/C {q_l['oi_pc']:.2f})은 아직 풀리지 않은 상태")

    # 4) 한 줄 결론 자동 생성
    news_prefix = f"'{user_headline.strip()}' 이슈 속에 " if user_headline.strip() else ""
    breadth_txt = f"11개 섹터 중 {len(up_sec)}개 상승으로 넓은 매수가 들어오며" if len(up_sec) >= 8 else (
        f"11개 섹터 중 {len(dn_sec)}개 하락으로 매도 우위 속에" if len(dn_sec) >= 8 else
        f"업종별 엇갈린 흐름(11개 중 {len(up_sec)}개 상승) 속에"
    )

    if spx_chg >= 0 and semi_div:
        one_liner = (
            f"{news_prefix}{breadth_txt} {spx_note}했지만, 반도체(SOX {sox_chg:+.2f}%)가 약세로 엇박자를 냈습니다. "
            f"단기 반등은 유효하나 중기 추세 전환 확정으로 보긴 이릅니다."
        )
    elif spx_chg >= 0 and rate_vix_div:
        one_liner = (
            f"{news_prefix}{breadth_txt} {spx_note}했으나, 미국 10년 금리({us10y['val']:.2f}%) 부담과 천장 저항이 남아 있습니다. "
            f"추격 매수보다 저항선 분할 대응이 유리한 구간입니다."
        )
    elif spx_chg >= 0.5 and sox_chg >= 0.5:
        one_liner = (
            f"{news_prefix}{breadth_txt} 지수와 반도체(SOX {sox_chg:+.2f}%)가 동반 강세를 보이며 {spx_note}했습니다. "
            f"다만 QQQ 단기 천장(${q_s['ceil']:,.0f}) 돌파 안착 여부를 확인해야 합니다."
        )
    elif spx_chg <= -0.5:
        one_liner = (
            f"{news_prefix}{breadth_txt} 지수가 밀리며(S&P {spx_chg:+.2f}%) 방어 심리가 커졌습니다. "
            f"QQQ 하락 주의선(${q_al:,.1f}) 지지 여부를 최우선으로 지켜봐야 합니다."
        )
    else:
        one_liner = (
            f"{news_prefix}{breadth_txt} {spx_note}하며 숨 고르기 장세가 이어졌습니다. "
            f"방향성이 확정되기 전까지 박스권 상단 추격은 자제하고 주요 일정 결과를 기다리는 구간입니다."
        )

    # 5) 기본 / 반대 시나리오 & 판단을 바꿀 조건 & 다음 판정 이벤트
    upcoming = [c for c in cal_rows if c["diff"] >= 0][:3]
    next_ev_str = " · ".join([f"{c['date'][5:]} {c['title'].split('·')[0].strip()}" for c in upcoming]) if upcoming else "등록된 임박 일정 없음"

    if spx_chg >= 0:
        base_case = f"QQQ 단기 박스권(${q_s['floor']:,.0f}–${q_s['ceil']:,.0f}) 상단 저항 테스트 지속" + (" 및 반도체 상대 약세 점검." if semi_div else ".")
    else:
        base_case = f"QQQ 하락 주의선(${q_al:,.1f}) 및 단기 바닥(${q_s['floor']:,.0f}) 지지력 테스트."

    risk_triggers = []
    if us10y and us10y["val"] >= 4.9:
        risk_triggers.append(f"10년물 금리({us10y['val']:.2f}%) 추가 상승")
    if semi_div:
        risk_triggers.append("반도체 2차 하락 확산")
    if brent and brent["val"] >= 85:
        risk_triggers.append(f"유가(${brent['val']:.1f}) 재급등")
    if not risk_triggers:
        risk_triggers.append("예상 밖 물가·정책 악재 출회")
    bear_case = f"{' 또는 '.join(risk_triggers)} 시 QQQ 주의선(${q_al:,.1f}) 이탈과 함께 변동성이 커질 수 있습니다."

    flip_conds = []
    if q_sma200:
        act = "회복" if q_spot < q_sma200 else "이탈"
        flip_conds.append(f"QQQ 200일선(${q_sma200:,.1f}) {act}")
    if spx and spx["sma200"]:
        act = "재이탈" if spx["val"] >= spx["sma200"] else "회복"
        flip_conds.append(f"S&P 500 200일선({spx['sma200']:,.0f}) {act}")
    if us10y:
        flip_conds.append("미 10년 금리 5.0% 아래 이틀 연속 마감" if us10y["val"] >= 4.95 else "미 10년 금리 5.0% 재돌파 여부")
    if q_al:
        flip_conds.append(f"QQQ 하락 주의선(${q_al:,.1f}) 방어 여부")

    # 6) 관심 종목 & 지수 이평선 추세 묶음
    above_all, between_ma, below_all = [], [], []
    for sym in CORE_TICKERS:
        if sym == "QQQ":
            continue
        _, code = trend_position(price_map.get(sym))
        if code == "above_all":
            above_all.append(sym)
        elif code == "between":
            between_ma.append(sym)
        elif code == "below_all":
            below_all.append(sym)

    return {
        "one_liner": one_liner,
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
        "spx_trend": trend_position(price_map.get("^GSPC") or price_map.get("SPY"))[0],
        "qqq_trend": trend_position(price_map.get("QQQ"))[0],
        "rut_trend": trend_position(price_map.get("^RUT") or price_map.get("IWM"))[0],
        "us10y_streak": us10y.get("over5_streak", 0) if us10y else 0,
    }


# ==================== 옵션 계산 엔진 ====================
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
    if not expirations:
        return None, None
    now = datetime.now(timezone.utc).date()
    parsed = [(e, max((datetime.strptime(e, "%Y-%m-%d").date() - now).days, 1)) for e in expirations]
    short_pool = [p for p in parsed if 3 <= p[1] <= 16]
    short_exp = min(short_pool, key=lambda x: abs(x[1] - 8))[0] if short_pool else min(parsed, key=lambda x: abs(x[1] - 10))[0]

    long_pool = [p for p in parsed if 25 <= p[1] <= 105 and p[0] != short_exp]
    if long_pool:
        long_exp = min(long_pool, key=lambda x: abs(x[1] - 50))[0]
    else:
        far_pool = [p for p in parsed if p[0] != short_exp]
        long_exp = min(far_pool, key=lambda x: abs(x[1] - 50))[0] if far_pool else short_exp
    return short_exp, long_exp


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


@st.cache_data(ttl=300, show_spinner=False)
def get_single_ticker_meta(symbol: str, cached_price: dict | None = None):
    try:
        tk = yf.Ticker(symbol)
        spot = cached_price["spot"] if cached_price else None
        chg_pct = cached_price["chg_pct"] if cached_price else 0.0
        hv20 = cached_price["hv20"] if cached_price else None

        if spot is None:
            hist = tk.history(period="2mo")
            if hist is not None and not hist.empty:
                closes = hist["Close"].dropna()
                if not closes.empty:
                    spot = float(closes.iloc[-1])
                    prev = float(closes.iloc[-2]) if len(closes) >= 2 else spot
                    chg_pct = ((spot - prev) / prev * 100.0) if prev else 0.0
                    hv20 = compute_hv20(closes)

        if spot is None:
            return None

        expirations = []
        try:
            expirations = list(tk.options) if tk.options else []
        except Exception:
            expirations = []

        return {"symbol": symbol, "spot": float(spot), "chg_pct": float(chg_pct), "hv20": hv20, "expirations": expirations}
    except Exception:
        return None


@st.cache_data(ttl=600, show_spinner=False)
def fetch_option_chain(symbol: str, expiry: str):
    chain = yf.Ticker(symbol).option_chain(expiry)
    calls, puts = chain.calls.copy(), chain.puts.copy()
    for df in (calls, puts):
        for col in ("openInterest", "volume", "impliedVolatility", "strike"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
        if "strike" in df.columns:
            df["strike"] = df["strike"].round(2)
    return calls, puts


@st.cache_data(ttl=600, show_spinner=False)
def analyze_horizon(symbol: str, spot: float, expiry: str, wide: bool = False):
    try:
        calls, puts = fetch_option_chain(symbol, expiry)
        if calls.empty and puts.empty:
            return None

        dte = get_dte(expiry)
        T = dte / 365.0
        r = 0.0425

        valid_ivs = pd.concat([
            calls.loc[calls["impliedVolatility"] > 0.05, "impliedVolatility"],
            puts.loc[puts["impliedVolatility"] > 0.05, "impliedVolatility"],
        ])
        fallback_iv = float(valid_ivs.median()) if len(valid_ivs) > 0 else 0.35

        c_sub = calls[["strike", "openInterest", "volume", "impliedVolatility"]].copy() if not calls.empty else pd.DataFrame(columns=["strike", "openInterest", "volume", "impliedVolatility"])
        p_sub = puts[["strike", "openInterest", "volume", "impliedVolatility"]].copy() if not puts.empty else pd.DataFrame(columns=["strike", "openInterest", "volume", "impliedVolatility"])

        c_sub["c_iv"] = np.where(c_sub["impliedVolatility"] > 0.05, c_sub["impliedVolatility"], fallback_iv) if not c_sub.empty else []
        p_sub["p_iv"] = np.where(p_sub["impliedVolatility"] > 0.05, p_sub["impliedVolatility"], fallback_iv) if not p_sub.empty else []

        c_grp = c_sub.groupby("strike", as_index=False).agg(c_oi=("openInterest", "sum"), c_vol=("volume", "sum"), c_iv=("c_iv", "mean")) if not c_sub.empty else pd.DataFrame(columns=["strike", "c_oi", "c_vol", "c_iv"])
        p_grp = p_sub.groupby("strike", as_index=False).agg(p_oi=("openInterest", "sum"), p_vol=("volume", "sum"), p_iv=("p_iv", "mean")) if not p_sub.empty else pd.DataFrame(columns=["strike", "p_oi", "p_vol", "p_iv"])

        df = pd.merge(c_grp, p_grp, on="strike", how="outer").fillna(0.0).sort_values("strike")
        if df.empty:
            return None

        df["c_iv"] = np.where(df["c_iv"] > 0.05, df["c_iv"], fallback_iv)
        df["p_iv"] = np.where(df["p_iv"] > 0.05, df["p_iv"], fallback_iv)

        c_gam = bs_gamma(spot, df["strike"].values, T, r, df["c_iv"].values)
        p_gam = bs_gamma(spot, df["strike"].values, T, r, df["p_iv"].values)
        df["c_gex"] = c_gam * df["c_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
        df["p_gex"] = -p_gam * df["p_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
        df["net_gex"] = df["c_gex"] + df["p_gex"]

        lo_m, hi_m = (0.62, 1.38) if wide else (0.75, 1.25)
        near = df[(df["strike"] >= spot * lo_m) & (df["strike"] <= spot * hi_m)].copy()
        if near.empty:
            near = df.copy()

        up = near[near["strike"] >= spot * 0.97]
        dn = near[near["strike"] <= spot * 1.03]

        if not up.empty and up["c_oi"].max() > 0:
            ceil = float(up.loc[up["c_oi"].idxmax(), "strike"]) if wide or up["c_gex"].max() <= 0 else float(up.loc[up["c_gex"].idxmax(), "strike"])
        else:
            ceil = float(near.loc[near["c_oi"].idxmax(), "strike"]) if near["c_oi"].max() > 0 else spot

        if not dn.empty and dn["p_oi"].max() > 0:
            floor = float(dn.loc[dn["p_oi"].idxmax(), "strike"]) if wide or dn["p_gex"].min() >= 0 else float(dn.loc[dn["p_gex"].idxmin(), "strike"])
        else:
            floor = float(near.loc[near["p_oi"].idxmax(), "strike"]) if near["p_oi"].max() > 0 else spot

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
            if v1 == 0:
                cand = float(grid[i])
            elif v1 * v2 < 0:
                cand = float(grid[i] + abs(v1) / (abs(v1) + abs(v2)) * (grid[i + 1] - grid[i]))
            else:
                continue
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

        return {
            "source": "실시간 옵션",
            "expiry": expiry, "dte": dte, "atm_iv": atm_iv * 100.0,
            "em_pct": em_pct, "em_low": spot - em_dollar, "em_high": spot + em_dollar,
            "ceil": ceil, "ceil2": ceil2, "floor": floor, "floor2": floor2,
            "breakout": spot > ceil * 1.01, "alert_line": al, "center": center,
            "net_gex": float(df["net_gex"].sum()),
            "vol_pc": (tot_p_vol / tot_c_vol) if tot_c_vol > 0 else 0.0,
            "oi_pc": (tot_p_oi / tot_c_oi) if tot_c_oi > 0 else 0.0,
            "near_df": near,
        }
    except Exception:
        return None


def make_baseline_pair(symbol: str, live_price: dict | None):
    b = BASELINE_CHANNELS[symbol]
    spot = live_price["spot"] if live_price else b["spot"]
    chg_pct = live_price["chg_pct"] if live_price else 0.0
    hv20 = live_price["hv20"] if live_price else None

    short_r = {
        "source": "최근 기준값", "expiry": "단기(1–2주)", "dte": 7, "atm_iv": b["iv"],
        "em_pct": b["em_s"], "em_low": spot * (1 - b["em_s"] / 100), "em_high": spot * (1 + b["em_s"] / 100),
        "ceil": b["s_ce"], "ceil2": b["l_ce"], "floor": b["s_fl"], "floor2": b["l_fl"],
        "breakout": spot > b["s_ce"] * 1.01, "alert_line": b["al"], "center": b["center"],
        "net_gex": 1.0 if spot >= b["al"] else -1.0, "vol_pc": b["oi_pc"], "oi_pc": b["oi_pc"],
        "near_df": pd.DataFrame(),
    }
    long_r = {
        "source": "최근 기준값", "expiry": "중장기(1–3개월)", "dte": 30, "atm_iv": b["iv"],
        "em_pct": b["em_l"], "em_low": spot * (1 - b["em_l"] / 100), "em_high": spot * (1 + b["em_l"] / 100),
        "ceil": b["l_ce"], "ceil2": None, "floor": b["l_fl"], "floor2": None,
        "breakout": spot > b["l_ce"] * 1.01, "alert_line": b["al"], "center": b["center"],
        "net_gex": 1.0 if spot >= b["al"] else -1.0, "vol_pc": b["oi_pc"], "oi_pc": b["oi_pc"],
        "near_df": pd.DataFrame(),
    }
    return spot, chg_pct, hv20, short_r, long_r


@st.cache_data(ttl=900, show_spinner=False)
def run_live_9stock_option_scan(price_snapshot_key: str, price_map: dict):
    results = {}
    for sym in CORE_TICKERS:
        p = price_map.get(sym)
        meta = get_single_ticker_meta(sym, p)
        if meta and meta["expirations"]:
            s_exp, l_exp = pick_short_and_long_expiries(meta["expirations"])
            sr = analyze_horizon(sym, meta["spot"], s_exp, wide=False)
            lr = analyze_horizon(sym, meta["spot"], l_exp, wide=True) if l_exp != s_exp else sr
            if sr and lr:
                results[sym] = (meta["spot"], meta["chg_pct"], meta["hv20"], sr, lr)
                time.sleep(0.2)
                continue
        results[sym] = make_baseline_pair(sym, p)
    return results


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


# ==================== 쉬운 한글 해석 & 차트 ====================
def status_label(spot: float, ceil: float, alert_line: float | None, net_gex: float):
    if alert_line is not None and spot < alert_line:
        return "🔴 흔들림 주의"
    if alert_line is None and net_gex < 0:
        return "🔴 흔들림 주의"
    if spot > ceil * 1.015:
        return "🚀 저항 돌파 중"
    if spot >= ceil * 0.985:
        return "🟠 천장 근처"
    return "🟢 안정 박스권"


def sentiment_label(oi_pc: float) -> str:
    if oi_pc >= 1.15:
        return "🛡️ 하락 대비 많음"
    if oi_pc >= 0.85:
        return "⚖️ 상승·하락 팽팽"
    return "🚀 상승 기대 우세"


def vol_temp_label(atm_iv: float, hv20: float | None) -> str:
    if hv20 is None or hv20 <= 0:
        return "⚖️ 보통"
    diff = atm_iv - hv20
    if diff <= -5.0:
        return "😌 차분함 (보험료 쌈)"
    if diff >= 5.0:
        return "🔥 긴장·과열 (이벤트 대기)"
    return "⚖️ 보통"


def make_plain_comment(symbol: str, spot: float, short_r: dict, long_r: dict) -> str:
    parts = []
    s_cw_gap = (short_r["ceil"] - spot) / spot * 100.0
    if short_r["breakout"]:
        parts.append(
            f"**{symbol}(${spot:,.2f})**은 기존 단기 천장(${short_r['ceil']:,.1f})을 뚫고 올라간 상태입니다. "
            f"단기 예상 상단은 **${short_r['em_high']:,.1f}**, 되밀릴 때 1차 바닥은 **${short_r['ceil']:,.1f} → ${short_r['floor']:,.1f}**입니다."
        )
    elif s_cw_gap <= 2.0:
        parts.append(
            f"**{symbol}(${spot:,.2f})**은 단기 천장(**${short_r['ceil']:,.1f}**) 바로 아래({s_cw_gap:+.1f}%)에 붙어 있습니다. "
            f"추격 매수보다 분할 익절이나 돌파 확인이 유리한 자리입니다."
        )
    else:
        parts.append(
            f"**{symbol}(${spot:,.2f})**은 단기 박스권(**${short_r['floor']:,.1f} – ${short_r['ceil']:,.1f}**) 안에 있습니다. "
            f"위쪽 단기 천장까지 **{s_cw_gap:+.1f}%** 여유가 있습니다."
        )

    al = short_r["alert_line"] or long_r["alert_line"]
    if al is not None:
        al_gap = (al - spot) / spot * 100.0
        if spot < al:
            parts.append(f"⚠️ 현재가가 하락 주의선(**${al:,.1f}**) 아래라 평소보다 흔들림이 커질 수 있습니다.")
        else:
            parts.append(f"아래쪽 **${al:,.1f}({al_gap:+.1f}%)** 선이 깨지지 않으면 급락 위험은 제한적입니다.")

    parts.append(
        f"중장기 큰 바닥은 **${long_r['floor']:,.1f}**, 큰 천장은 **${long_r['ceil']:,.1f}**({sentiment_label(long_r['oi_pc'])})입니다."
    )
    return " ".join(parts)


def build_dual_channel_chart(symbol: str, spot: float, short_r: dict, long_r: dict, show_plan: bool):
    fig = go.Figure()
    if math.isfinite(short_r["em_low"]) and math.isfinite(short_r["em_high"]):
        fig.add_shape(
            type="rect", x0=short_r["em_low"], x1=short_r["em_high"], y0=0.78, y1=1.22,
            fillcolor="rgba(56, 189, 248, 0.25)", line=dict(color="rgba(56, 189, 248, 0.7)", width=1),
        )
    if math.isfinite(long_r["em_low"]) and math.isfinite(long_r["em_high"]):
        fig.add_shape(
            type="rect", x0=long_r["em_low"], x1=long_r["em_high"], y0=-0.22, y1=0.22,
            fillcolor="rgba(168, 85, 247, 0.25)", line=dict(color="rgba(168, 85, 247, 0.7)", width=1),
        )

    fig.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", line_width=2)

    pts = [
        (short_r["floor"], 1.0, f"단기바닥<br>${short_r['floor']:,.1f}", "#22c55e", "diamond", "bottom center"),
        (short_r["ceil"], 1.0, f"단기천장<br>${short_r['ceil']:,.1f}", "#ef4444", "diamond", "top center"),
        (long_r["floor"], 0.0, f"큰바닥<br>${long_r['floor']:,.1f}", "#16a34a", "diamond", "bottom center"),
        (long_r["center"], 0.0, f"중심가<br>${long_r['center']:,.1f}", "#c084fc", "circle-open", "bottom center"),
        (long_r["ceil"], 0.0, f"큰천장<br>${long_r['ceil']:,.1f}", "#dc2626", "diamond", "top center"),
    ]
    if short_r["alert_line"] is not None:
        pts.append((short_r["alert_line"], 1.0, f"주의선<br>${short_r['alert_line']:,.1f}", "#f59e0b", "x", "top center"))
    if show_plan and symbol in TARGET_PLANS:
        if TARGET_PLANS[symbol]["t1"]:
            pts.append((TARGET_PLANS[symbol]["t1"], 1.0, f"1차목표<br>${TARGET_PLANS[symbol]['t1']:,.1f}", "#38bdf8", "star", "top center"))
        if TARGET_PLANS[symbol]["t2"]:
            pts.append((TARGET_PLANS[symbol]["t2"], 0.0, f"2차목표<br>${TARGET_PLANS[symbol]['t2']:,.1f}", "#06b6d4", "star", "top center"))

    for x, y, txt, col, sym, pos in pts:
        if x is None or not math.isfinite(x):
            continue
        fig.add_trace(go.Scatter(
            x=[x], y=[y], mode="markers+text",
            marker=dict(size=13, color=col, symbol=sym, line=dict(width=1.5, color="#0f172a")),
            text=[txt], textposition=pos,
            hovertemplate=f"{txt.replace('<br>', ': ')}<extra></extra>",
            showlegend=False,
        ))

    fig.add_trace(go.Scatter(
        x=[spot, spot], y=[1.0, 0.0], mode="markers",
        marker=dict(size=11, color="#f8fafc", line=dict(width=2, color="#0f172a")),
        hovertemplate=f"현재가: ${spot:,.2f}<extra></extra>",
        showlegend=False,
    ))

    fig.update_layout(
        title=f"{symbol} 단기(파랑) vs 중장기(보라) 가격 지도 — 현재가 ${spot:,.2f}",
        height=310, margin=dict(l=10, r=10, t=48, b=20),
        yaxis=dict(
            tickmode="array", tickvals=[0.0, 1.0],
            ticktext=[f"중장기<br>({long_r['dte']}일)", f"단기<br>({short_r['dte']}일)"],
            range=[-0.65, 1.65], showgrid=False,
        ),
        xaxis=dict(title="가격 ($)"),
        template="plotly_dark",
    )
    return fig


def get_calendar_rows():
    today_kst = datetime.now(KST).date()
    rows = []
    for ev in EVENT_CALENDAR:
        diff = (datetime.strptime(ev["date"], "%Y-%m-%d").date() - today_kst).days
        dday = f"D-{diff}" if diff > 0 else ("🔥 오늘" if diff == 0 else f"종료({abs(diff)}일전)")
        rows.append({**ev, "diff": diff, "dday": dday})
    rows.sort(key=lambda x: x["date"])
    return rows


def build_structured_briefing(
    analysis: dict,
    indices: list[dict],
    macros: list[dict],
    core_data: dict,
    cal_rows: list[dict],
) -> str:
    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    valid_idx = [x for x in indices if x.get("ok")]
    t_date = valid_idx[0]["last_date"] if valid_idx else "최신 마감"

    lines = [
        f"📌 [미국장 마감 브리핑 | {t_date} 마감 기준]",
        "",
        f"■ 한 줄 결론",
        f"{analysis['one_liner']}",
        "",
        f"· 기본 시나리오: {analysis['base_case']}",
        f"· 반대 시나리오: {analysis['bear_case']}",
        f"· 판단 바꿀 조건: {analysis['flip_conds']}",
        f"· 다음 판정 일정: {analysis['next_events']}",
        "",
        "■ 1. 지수 & 거시 신호등",
    ]
    lines.append(" · 지수: " + " / ".join([f"{x['label']} {x['val_str']}({x['chg_pct']:+.2f}%)" for x in valid_idx]))
    lines.append(" · 거시: " + " / ".join([f"{m['status']}{m['label']} {m['val_str']}" for m in macros if m.get("ok")]))

    lines.extend([
        "",
        f"■ 2. 업종 강약 & 핵심 엇박자",
        f" · 11개 섹터 중 {analysis['up_cnt']}개 상승 · {analysis['dn_cnt']}개 하락",
        f" · 강세: {analysis['lead_sec']} | 부진: {analysis['lag_sec']}",
    ])
    if analysis["divergences"]:
        for dv in analysis["divergences"]:
            lines.append(f" · 엇박자: {dv}")

    lines.extend([
        "",
        "■ 3. 관심 종목 단기·중장기 가격 지도",
    ])
    for sym in CORE_TICKERS:
        if sym not in core_data:
            continue
        sp, cg, _, sr, lr = core_data[sym]
        al = sr["alert_line"] or lr["alert_line"]
        st_b = status_label(sp, sr["ceil"], al, sr["net_gex"])
        al_txt = f"주의선 ${al:,.1f}" if al else "주의선 —"
        lines.append(
            f" · {sym} ${sp:,.2f}({cg:+.1f}%) [{st_b}] "
            f"| 단기 ${sr['floor']:,.0f}–${sr['ceil']:,.0f} "
            f"| 중장기 ${lr['floor']:,.0f}–${lr['ceil']:,.0f} ({al_txt})"
        )

    lines.extend([
        "",
        f"■ 4. 추세(이평선) 요약",
        f" · 강세(전 이평 위): {', '.join(analysis['above_all']) if analysis['above_all'] else '없음'}",
        f" · 혼조(50·200일 사이): {', '.join(analysis['between_ma']) if analysis['between_ma'] else '없음'}",
        f" · 약세(이평 아래): {', '.join(analysis['below_all']) if analysis['below_all'] else '없음'}",
        "",
        f"(생성: {now_str} KST · 투자 판단 참고용)",
    ])
    return "\n".join(lines)


# ==================== 세션 초기화 & 상단 공통 바 ====================
if "active_ticker" not in st.session_state:
    st.session_state.active_ticker = "NVDA"
if "ticker_input" not in st.session_state:
    st.session_state.ticker_input = "NVDA"
if "live_scan_done" not in st.session_state:
    st.session_state.live_scan_done = False


def _pick_ticker(sym: str):
    clean = sym.strip().upper()
    if clean:
        st.session_state.active_ticker = clean
        st.session_state.ticker_input = clean


h1, h2 = st.columns([4, 1])
h1.title("🗺️ 미국주식 쉬운 가격 지도")
if h2.button("🔄 새로고침", use_container_width=True):
    st.cache_data.clear()
    st.session_state.live_scan_done = False
    st.rerun()

menu = st.radio(
    "메뉴 선택",
    ["📰 마감 브리핑", "🗺️ 9종목 한눈에", "🔍 종목 검색 · 가격지도", "📅 주요 일정"],
    horizontal=True,
    label_visibility="collapsed",
)

cal_rows = get_calendar_rows()

if menu != "📅 주요 일정":
    price_map = fetch_all_market_prices()
    macro_data = parse_macro_from_batch(price_map)

    m_cols = st.columns(4)
    for idx, m in enumerate(macro_data):
        if m.get("ok"):
            m_cols[idx].metric(f"{m['status'][:2]} {m['label']}", m["val_str"], f"{m['chg_pct']:+.1f}%", delta_color="inverse")
        else:
            m_cols[idx].metric(m["label"], "—", "대기")

    if st.session_state.live_scan_done:
        snap_key = datetime.now(KST).strftime("%Y-%m-%d-%H")
        core_data = run_live_9stock_option_scan(snap_key, price_map)
    else:
        core_data = {sym: make_baseline_pair(sym, price_map.get(sym)) for sym in CORE_TICKERS}

    # 나스닥(QQQ) 마스터 신호등
    q_spot, q_chg, _, q_s, q_l = core_data["QQQ"]
    q_al = q_s["alert_line"] or q_l["alert_line"]
    q_al_str = f"${q_al:,.1f} ({(q_al-q_spot)/q_spot*100:+.1f}%)" if q_al else "—"
    q_st = status_label(q_spot, q_s["ceil"], q_al, q_s["net_gex"])
    q_msg = (
        f"**나스닥(QQQ) 시장 신호등: {q_st}** | 현재가 **${q_spot:,.2f}** ({q_chg:+.2f}%)  \n"
        f"단기 **${q_s['floor']:,.0f} – ${q_s['ceil']:,.0f}** · "
        f"중장기 **${q_l['floor']:,.0f} – ${q_l['ceil']:,.0f}** · "
        f"하락 주의선 **{q_al_str}**"
    )
    if q_st.startswith("🔴"):
        st.error("🚨 " + q_msg)
    elif q_st.startswith("🟠"):
        st.warning(q_msg)
    else:
        st.success(q_msg)


# ==================== MENU 1: 미국장 마감 분석 요약 (메인 브리핑) ====================
if menu == "📰 마감 브리핑":
    indices = parse_indices_from_batch(price_map)
    sectors = parse_sectors_from_batch(price_map)

    user_headline = st.text_input(
        "✏️ 오늘의 돌발 뉴스 한 줄 덧붙이기 (선택)",
        placeholder="예: 트럼프 대중 칩법안 서명 방침 / 미·중 휴전 연장 (비워둬도 자동 분석됩니다)",
    )

    analysis = generate_daily_analysis(indices, macro_data, sectors, core_data, price_map, cal_rows, user_headline)

    # 1. 최종 한 줄 결론 & 시나리오 박스
    st.subheader("📌 오늘 장 한 줄 결론 & 시나리오")
    st.info(f"**한 줄 결론:** {analysis['one_liner']}")

    st.markdown(
        f"- **기본 시나리오:** {analysis['base_case']}\n"
        f"- **반대 시나리오:** {analysis['bear_case']}\n"
        f"- **판단을 바꿀 조건:** {analysis['flip_conds']}\n"
        f"- **다음 판정 이벤트:** {analysis['next_events']}"
    )

    # 2. 5대 지수 스냅샷
    st.markdown("##### 📊 미국 주요 지수 마감")
    i_cols = st.columns(len(indices))
    for i, item in enumerate(indices):
        if item.get("ok"):
            i_cols[i].metric(item["label"], item["val_str"], f"{item['chg_pct']:+.2f}%")
        else:
            i_cols[i].metric(item["label"], "—", "대기")

    # 3. 11개 섹터 강약 + 핵심 엇박자
    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown(f"##### 🧭 11개 섹터 흐름 ({analysis['up_cnt']}상승 · {analysis['dn_cnt']}하락)")
        st.markdown(f"- **강세 주도:** {analysis['lead_sec']}\n- **상대 부진:** {analysis['lag_sec']}")
        if sectors:
            sdf = pd.DataFrame(sectors)
            s_cols = ["#22c55e" if v >= 0 else "#ef4444" for v in sdf["chg_pct"]]
            fig_s = go.Figure(go.Bar(
                x=sdf["chg_pct"], y=sdf["name"], orientation="h",
                marker_color=s_cols, text=[f"{v:+.1f}%" for v in sdf["chg_pct"]],
                textposition="outside",
            ))
            fig_s.update_layout(
                height=290, margin=dict(l=5, r=25, t=10, b=10),
                yaxis=dict(autorange="reversed"), xaxis_title="등락률 (%)",
                template="plotly_dark",
            )
            st.plotly_chart(fig_s, use_container_width=True)

    with col_r:
        st.markdown("##### ⚡ 핵심 엇박자 (다이버전스) & 추세")
        if analysis["divergences"]:
            for dv in analysis["divergences"]:
                st.warning(f"⚠️ {dv}")
        else:
            st.success("🟢 지수·반도체·금리 간 뚜렷한 엇박자 없음")

        st.markdown(
            f"**지수 추세 (50·200일선 기준)**\n"
            f"- **S&P 500:** {analysis['spx_trend']}\n"
            f"- **나스닥(QQQ):** {analysis['qqq_trend']}\n"
            f"- **러셀2000:** {analysis['rut_trend']}\n\n"
            f"**관심 종목 추세 분류**\n"
            f"- 🟢 **강세(이평 위):** {', '.join(analysis['above_all']) if analysis['above_all'] else '없음'}\n"
            f"- 🟡 **혼조(이평 사이):** {', '.join(analysis['between_ma']) if analysis['between_ma'] else '없음'}\n"
            f"- 🔴 **약세(이평 아래):** {', '.join(analysis['below_all']) if analysis['below_all'] else '없음'}"
        )

    # 4. 단톡방·메모장 복사용 완성 브리핑
    st.markdown("##### 📋 단톡방·메모장 복사용 마감 브리핑 (우측 상단 복사 버튼)")
    st.code(build_structured_briefing(analysis, indices, macro_data, core_data, cal_rows), language="text")

    # 5. 종목별 최신 헤드라인
    with st.expander("🗞️ 종목별 최신 영문 뉴스 헤드라인 보기"):
        ntk = st.selectbox("뉴스 볼 종목", CORE_TICKERS, index=6)
        news_list = fetch_ticker_news(ntk, limit=5)
        if news_list:
            for n in news_list:
                dtag = f"`{n['date']}` " if n["date"] else ""
                if n["link"]:
                    st.markdown(f"- {dtag}**[{n['title']}]({n['link']})** *(출처: {n['publisher']})*")
                else:
                    st.markdown(f"- {dtag}**{n['title']}** *(출처: {n['publisher']})*")
        else:
            st.caption("현재 조회되는 최신 뉴스가 없거나 야후 뉴스가 일시 지연 중입니다.")


# ==================== MENU 2: 9종목 한눈에 ====================
elif menu == "🗺️ 9종목 한눈에":
    c_btn, c_info = st.columns([2, 3])
    if c_btn.button("🔄 9종목 옵션 실시간 스캔", use_container_width=True, type="primary"):
        with st.spinner("야후 파이낸스에서 9종목 최신 옵션 채널 순차 스캔 중 (약 8초)..."):
            st.session_state.live_scan_done = True
            snap_key = datetime.now(KST).strftime("%Y-%m-%d-%H")
            core_data = run_live_9stock_option_scan(snap_key, price_map)
        st.rerun()

    src_label = "✅ 최신 옵션 실시간 스캔 완료 (15분 캐시)" if st.session_state.live_scan_done else "⚡ 빠른 보기 모드 (실시간 주가 + 최근 옵션 채널 · 갱신은 좌측 버튼)"
    c_info.caption(src_label)

    rows_ui, buf_rows = [], []
    for sym in CORE_TICKERS:
        sp, cg, _, sr, lr = core_data[sym]
        al = sr["alert_line"] or lr["alert_line"]
        al_gap = ((al - sp) / sp * 100.0) if al else None
        st_b = status_label(sp, sr["ceil"], al, sr["net_gex"])
        tr_lbl, _ = trend_position(price_map.get(sym))
        s_ce = f"${sr['ceil']:,.1f}*" if sr["breakout"] else f"${sr['ceil']:,.1f}"
        rows_ui.append({
            "종목": sym,
            "현재 상태": st_b,
            "현재가($)": round(sp, 2),
            "등락": f"{cg:+.1f}%",
            "단기 바닥–천장 (1–2주)": f"${sr['floor']:,.1f} – {s_ce}",
            "중장기 바닥–천장 (1–3개월)": f"${lr['floor']:,.1f} – ${lr['ceil']:,.1f}",
            "깨지면 주의": f"${al:,.1f} ({al_gap:+.1f}%)" if al is not None else "—",
            "이평 추세": tr_lbl.split(" ")[0] + " " + tr_lbl.split(" ")[1],
            "큰손 심리": sentiment_label(lr["oi_pc"]),
        })
        if al_gap is not None:
            buf_rows.append({"symbol": sym, "gap": al_gap})

    st.dataframe(pd.DataFrame(rows_ui), use_container_width=True, hide_index=True)

    if buf_rows:
        bdf = pd.DataFrame(buf_rows).sort_values("gap", ascending=False)
        b_cols = ["#ef4444" if g > 0 else ("#f59e0b" if g > -6.0 else "#22c55e") for g in bdf["gap"]]
        fig_b = go.Figure(go.Bar(
            x=bdf["symbol"], y=bdf["gap"], marker_color=b_cols,
            text=[f"{g:+.1f}%" for g in bdf["gap"]], textposition="outside",
        ))
        fig_b.add_hline(y=0, line_color="#f8fafc", line_width=1.5)
        fig_b.add_hline(y=-5.0, line_dash="dot", line_color="#f59e0b", annotation_text="주의선 -5%")
        fig_b.update_layout(
            title="하락 주의선까지 남은 안전거리 (%) — 아래로 길수록 안전 쿠션이 두꺼움",
            height=280, margin=dict(l=12, r=12, t=45, b=20),
            yaxis_title="주의선까지 거리 (%)", template="plotly_dark",
        )
        st.plotly_chart(fig_b, use_container_width=True)


# ==================== MENU 3: 종목 검색 · 쉬운 가격 지도 ====================
elif menu == "🔍 종목 검색 · 가격지도":
    b_cols = st.columns(5)
    for idx, t in enumerate(CORE_TICKERS):
        b_cols[idx % 5].button(
            t, key=f"quick_{t}", use_container_width=True,
            type="primary" if st.session_state.active_ticker == t else "secondary",
            on_click=_pick_ticker, args=(t,),
        )

    with st.form("ticker_search_form", clear_on_submit=False):
        sc1, sc2 = st.columns([3, 1])
        typed = sc1.text_input(
            "미국 티커 검색", key="ticker_input", label_visibility="collapsed",
            placeholder="아무 미국 주식 티커 입력 (예: TSLA, AAPL, AVGO, SPY)",
        )
        submitted = sc2.form_submit_button("🔍 검색", use_container_width=True)
        if submitted and typed.strip():
            st.session_state.active_ticker = typed.strip().upper()

    ticker = st.session_state.active_ticker

    with st.spinner(f"{ticker} 주가 및 단기·중장기 옵션 가격 지도 불러오는 중..."):
        meta = get_single_ticker_meta(ticker, price_map.get(ticker))

    short_r, long_r = None, None
    spot, chg_pct, hv20, expirations = None, 0.0, None, []

    if meta:
        spot, chg_pct, hv20, expirations = meta["spot"], meta["chg_pct"], meta["hv20"], meta["expirations"]
        if expirations:
            s_exp, l_exp = pick_short_and_long_expiries(expirations)
            short_r = analyze_horizon(ticker, spot, s_exp, wide=False)
            long_r = analyze_horizon(ticker, spot, l_exp, wide=True) if l_exp != s_exp else short_r

    if (short_r is None or long_r is None) and ticker in BASELINE_CHANNELS:
        spot, chg_pct, hv20, short_r, long_r = make_baseline_pair(ticker, price_map.get(ticker))
        st.info("⚠️ 야후 파이낸스 옵션 서버가 일시 지연 중이라, 최근 검증 기준값 + 현재가로 표시했습니다.")

    if spot is None:
        st.error(f"'{ticker}' 주가 데이터를 불러오지 못했습니다. 미국 상장 티커(예: TSLA, NVDA, SPY)인지 확인해 주세요.")
    elif short_r is None or long_r is None:
        st.metric(f"{ticker} 현재가", f"${spot:,.2f}", f"{chg_pct:+.2f}%")
        st.warning(f"'{ticker}'은(는) 현재 야후 파이낸스 옵션 체인이 조회되지 않습니다.")
    else:
        alert_line = short_r["alert_line"] or long_r["alert_line"]
        st_badge = status_label(spot, short_r["ceil"], alert_line, short_r["net_gex"])

        top_a, top_b, top_c = st.columns(3)
        top_a.metric(f"{ticker} 현재가", f"${spot:,.2f}", f"{chg_pct:+.2f}%")
        top_b.metric("현재 위치 상태", st_badge, vol_temp_label(long_r["atm_iv"], hv20))
        top_c.metric("큰손 시장 심리", sentiment_label(long_r["oi_pc"]), f"{long_r['source']}")

        plain_msg = make_plain_comment(ticker, spot, short_r, long_r)
        if st_badge.startswith("🔴"):
            st.error("💡 **3초 요약:** " + plain_msg)
        elif st_badge.startswith("🟠") or st_badge.startswith("🚀"):
            st.warning("💡 **3초 요약:** " + plain_msg)
        else:
            st.success("💡 **3초 요약:** " + plain_msg)

        col_s, col_l = st.columns(2)
        with col_s:
            st.markdown(f"#### ⚡ 단기 가격표 *({short_r['expiry']})*")
            s_cw_gap = (short_r["ceil"] - spot) / spot * 100.0
            s_pw_gap = (short_r["floor"] - spot) / spot * 100.0
            st.markdown(
                f"- **🔴 상단 천장 (1차 저항):** `${short_r['ceil']:,.1f}` ({s_cw_gap:+.1f}%)"
                + (f" → 돌파 시 `${short_r['ceil2']:,.1f}`" if short_r["ceil2"] else "")
                + f"\n- **📦 단기 예상 박스권:** `${short_r['em_low']:,.1f} – ${short_r['em_high']:,.1f}` (±{short_r['em_pct']:.1f}%)"
                + (f"\n- **⚠️ 하락 주의선:** `${short_r['alert_line']:,.1f}` ({(short_r['alert_line']-spot)/spot*100:+.1f}%)" if short_r["alert_line"] else "\n- **⚠️ 하락 주의선:** 박스권 안정")
                + f"\n- **🟢 하단 바닥 (1차 지지):** `${short_r['floor']:,.1f}` ({s_pw_gap:+.1f}%)"
                + (f" → 2차 `${short_r['floor2']:,.1f}`" if short_r["floor2"] else "")
                + f"\n- **단기 심리:** {sentiment_label(short_r['oi_pc'])}"
            )

        with col_l:
            st.markdown(f"#### 🏔️ 중장기 가격표 *({long_r['expiry']})*")
            l_cw_gap = (long_r["ceil"] - spot) / spot * 100.0
            l_pw_gap = (long_r["floor"] - spot) / spot * 100.0
            st.markdown(
                f"- **🔴 큰 천장 (강한 저항):** `${long_r['ceil']:,.1f}` ({l_cw_gap:+.1f}%)"
                + (f" → 2차 `${long_r['ceil2']:,.1f}`" if long_r["ceil2"] else "")
                + f"\n- **📦 중장기 예상 박스권:** `${long_r['em_low']:,.1f} – ${long_r['em_high']:,.1f}` (±{long_r['em_pct']:.1f}%)"
                + f"\n- **🟣 세력 중심가 (자석):** `${long_r['center']:,.1f}` ({(long_r['center']-spot)/spot*100:+.1f}%)"
                + f"\n- **🟢 큰 바닥 (강한 지지):** `${long_r['floor']:,.1f}` ({l_pw_gap:+.1f}%)"
                + (f" → 최후 `${long_r['floor2']:,.1f}`" if long_r["floor2"] else "")
                + f"\n- **중장기 심리:** {sentiment_label(long_r['oi_pc'])}"
            )

        opt_c1, opt_c2 = st.columns(2)
        show_plan = opt_c1.checkbox("🎯 내 목표 매도가 표시 (개인용)", value=False)
        show_pro = opt_c2.checkbox("🔧 전문가 상세 차트 보기", value=False)

        if show_plan and ticker in TARGET_PLANS:
            plan = TARGET_PLANS[ticker]
            t1_txt = f"1차 ${plan['t1']} ({plan['q1']}주)" if plan["t1"] else "1차 없음"
            t2_txt = f"2차 ${plan['t2']} ({plan['q2']}주)" if plan["t2"] else "2차 없음"
            st.info(f"🎯 **내 분할 매도 계획 ({ticker}):** {t1_txt} · {t2_txt} | {plan['note']}")

        st.plotly_chart(build_dual_channel_chart(ticker, spot, short_r, long_r, show_plan), use_container_width=True)

        if show_pro and expirations:
            st.divider()
            st.subheader("🔧 전문가 상세 차트 (매물 벽 · 만기별 변동성)")
            pro_exp = st.selectbox("만기 선택", expirations, index=0)
            pro_r = analyze_horizon(ticker, spot, pro_exp, wide=False)
            if pro_r and not pro_r["near_df"].empty:
                vdf = pro_r["near_df"]
                vdf = vdf[(vdf["strike"] >= spot * 0.80) & (vdf["strike"] <= spot * 1.20)]
                fig_oi = go.Figure()
                fig_oi.add_trace(go.Bar(x=vdf["strike"], y=vdf["c_oi"], name="저항 매물(콜)", marker_color="#ef4444"))
                fig_oi.add_trace(go.Bar(x=vdf["strike"], y=-vdf["p_oi"], name="지지 매물(풋)", marker_color="#22c55e"))
                fig_oi.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", annotation_text=f"${spot:.1f}")
                fig_oi.update_layout(
                    title=f"{ticker} ({pro_exp}) 가격대별 저항(위) · 지지(아래) 매물 벽",
                    barmode="relative", height=300, margin=dict(l=12, r=12, t=42, b=20),
                    template="plotly_dark",
                )
                st.plotly_chart(fig_oi, use_container_width=True)

            term_exps = select_expirations_by_targets(expirations, [3, 12, 25, 45, 75], max_dte=110)
            t_rows = []
            for te in term_exps:
                tr = analyze_horizon(ticker, spot, te, wide=False)
                if tr:
                    t_rows.append({
                        "만기일": te, "남은일": tr["dte"],
                        "예상 박스권($)": f"${tr['em_low']:,.1f} – ${tr['em_high']:,.1f}",
                        "바닥": round(tr["floor"], 1), "천장": round(tr["ceil"], 1),
                        "IV(%)": round(tr["atm_iv"], 1), "심리": sentiment_label(tr["oi_pc"]),
                    })
            if t_rows:
                st.dataframe(pd.DataFrame(t_rows), use_container_width=True, hide_index=True)

        with st.expander("📖 처음 보는 분을 위한 10초 설명"):
            st.markdown(
                """
                - **🔴 천장 (저항가):** 주가가 오르면 팔려는 물량이 쏟아져 막히기 쉬운 가격입니다.
                - **🟢 바닥 (지지가):** 주가가 떨어질 때 큰손들이 받쳐주며 버티기 쉬운 방어선입니다.
                - **📦 예상 박스권:** 옵션 시장이 예상한 정상 주행 범위(약 68% 확률)입니다.
                - **⚠️ 하락 주의선:** 이 가격 아래로 깨지면 평소보다 출렁임이 거칠어질 수 있는 경보선입니다.
                - **🟣 세력 중심가:** 만기일이 다가올수록 주가가 자석처럼 끌려가기 쉬운 평균 가격대입니다.
                """
            )


# ==================== MENU 4: 주요 일정 ====================
elif menu == "📅 주요 일정":
    st.subheader("📅 앞으로 꼭 봐야 할 주요 경제 · 실적 일정")
    st.caption("미국 현지 날짜 기준 · 한국시간(KST) D-Day 자동 표시 (즉시 로딩)")

    hot = [c for c in cal_rows if 0 <= c["diff"] <= 14]
    if hot:
        st.markdown("##### 🔥 2주 안에 다가오는 핵심 일정")
        for ev in hot:
            msg = f"**[{ev['dday']} · {ev['date']}] {ev['title']}** ({ev['tickers']}) — {ev['check']}"
            if ev["imp"].startswith("🔴"):
                st.error(msg)
            else:
                st.warning(msg)

    fc1, fc2 = st.columns([3, 1])
    cats = ["금리·물가", "락업·실적", "정책·이슈", "세금·만기"]
    picked = fc1.multiselect("종류별 보기", cats, default=cats)
    hide_past = fc2.checkbox("지난 일정 숨김", value=True)

    f_cal = [c for c in cal_rows if c["cat"] in picked and (not hide_past or c["diff"] >= 0)]
    if f_cal:
        st.dataframe(
            pd.DataFrame([
                {
                    "D-Day": c["dday"],
                    "날짜": c["date"],
                    "중요도": c["imp"],
                    "분류": c["cat"],
                    "일정": c["title"],
                    "관련 종목": c["tickers"],
                    "체크포인트": c["check"],
                }
                for c in f_cal
            ]),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("선택한 조건에 맞는 일정이 없습니다.")
