from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import math
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

st.set_page_config(
    page_title="미국주식 가격 지도 (단기·중장기 채널)",
    page_icon="🗺️",
    layout="centered",
)

KST = timezone(timedelta(hours=9))

CORE_TICKERS = ["QQQ", "GOOGL", "ANT", "SPCX", "PLTR", "ANET", "NVDA", "AMZN", "META"]

# 개인 목표 매도가 (기본 화면에서는 숨김 — 체크박스 켤 때만 표시)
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
    {"key": "SOX", "label": "반도체(SOX)", "tickers": ["^SOX", "SOXX"], "fmt": "{:,.2f}"},
    {"key": "HYG", "label": "회사채(HYG)", "tickers": ["HYG"], "fmt": "${:,.2f}"},
]

EVENT_CALENDAR = [
    {"date": "2026-12-28", "cat": "정책·이슈", "imp": "🔴 최상", "title": "싱가포르 법원 '메가스피드' 형사 기소", "tickers": "NVDA, QQQ", "check": "엔비디아 칩 밀수 이슈로 $140·$134 지지선 버티는지 확인"},
    {"date": "2026-12-29", "cat": "세금·만기", "imp": "🟠 상", "title": "한국 2026년 미국주식 결제 마감일", "tickers": "전 종목", "check": "올해 귀속 양도세 매도 마감 (이후 체결분은 내년 귀속)"},
    {"date": "2026-12-30", "cat": "금리·물가", "imp": "🔴 최상", "title": "미국 12월 FOMC 의사록 공개", "tickers": "QQQ, 전 종목", "check": "내년 금리 인상 횟수(2회 vs 3회) 연준 내부 분위기 확인"},
    {"date": "2027-01-04", "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽 1차 락업 직전 마지막 거래일", "tickers": "ANT", "check": "락업 해제 전 단기 급등분 분할 익절 마감 시점"},
    {"date": "2027-01-05", "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 1차 보호예수 해제 (3.03억 주)", "tickers": "ANT", "check": "대규모 매물 출회 가능성 — 단기 바닥($140) 지지 여부 확인"},
    {"date": "2027-01-08", "cat": "금리·물가", "imp": "🔴 최상", "title": "[핵심 주] 미국 12월 고용 발표 / 텍사스 주의회 개원", "tickers": "QQQ, 전 종목", "check": "고용 둔화 여부 + 텍사스 AI 데이터센터 전력 규제안 체크"},
    {"date": "2027-01-13", "cat": "금리·물가", "imp": "🔴 최상", "title": "[핵심 주] 미국 12월 소비자물가(CPI) 발표", "tickers": "QQQ, 10년 금리", "check": "연초 가격 인상으로 물가가 다시 튀는지 확인 (1월 최대 변수)"},
    {"date": "2027-01-14", "cat": "금리·물가", "imp": "🟠 상", "title": "[핵심 주] 연준 단기채 매입(RMP) 종료 / 한은 금통위", "tickers": "QQQ, 원/달러", "check": "연준 유동성 공급 연장 여부 및 한국 기준금리 결정"},
    {"date": "2027-01-15", "cat": "세금·만기", "imp": "🔴 최상", "title": "1월 정기 옵션 만기일 (큰손 풋 집중)", "tickers": "QQQ, NVDA, GOOGL, ANT", "check": "1월 중순 하락 보험 물량이 몰린 날 — 만기 전후 흔들림 주의"},
    {"date": "2027-01-19", "cat": "락업·실적", "imp": "🔴 최상", "title": "앤트로픽(ANT) 2차 보호예수 해제 (3.53억 주)", "tickers": "ANT", "check": "1월 하순 추가 매물 소화 및 바닥 다지기 여부 확인"},
    {"date": "2027-01-22", "cat": "락업·실적", "imp": "🟠 상", "title": "스페이스X(SPCX) 실적(예정) / 미국 관세 청문회", "tickers": "SPCX, QQQ", "check": "SPCX 대규모 설비투자 부담 및 의회 스타링크 조사 이슈 확인"},
    {"date": "2027-01-27", "cat": "금리·물가", "imp": "🔴 최상", "title": "미국 1월 FOMC 기준금리 결정", "tickers": "QQQ, 전 종목", "check": "금리 추가 인상 여부와 3월 추가 인상 예고 여부 확인"},
    {"date": "2027-01-28", "cat": "금리·물가", "imp": "🟠 상", "title": "미국 12월 PCE 물가 발표", "tickers": "QQQ, 10년 금리", "check": "연준이 가장 중시하는 물가 지표 둔화 여부"},
    {"date": "2027-02-01", "cat": "락업·실적", "imp": "🔴 최상", "title": "팔란티어(PLTR) 4분기 실적 발표 (예정)", "tickers": "PLTR", "check": "실적 전후 ±15% 큰 변동성 예고 — 중장기 지지선($180대) 관찰"},
    {"date": "2027-02-02", "cat": "락업·실적", "imp": "🟠 상", "title": "앤트로픽(ANT) 3차 보호예수 해제 (3.53억 주)", "tickers": "ANT", "check": "3차례 락업 물량 소화 완료 구간"},
    {"date": "2027-02-04", "cat": "락업·실적", "imp": "🔴 최상", "title": "빅테크 4분기 실적 시즌 (구글·아마존·메타·엔비디아)", "tickers": "GOOGL, AMZN, META, NVDA, ANET", "check": "2027년 AI 투자(CapEx) 계획과 실제 현금흐름 회복 여부가 핵심"},
    {"date": "2027-02-15", "cat": "정책·이슈", "imp": "🟠 상", "title": "해외 데이터센터 대중국 라이선스 마감", "tickers": "NVDA, ANET", "check": "해외 AI 칩 우회 규제 강도 확인"},
    {"date": "2027-03-19", "cat": "세금·만기", "imp": "🟠 상", "title": "1분기 대형 옵션 만기 (네 마녀의 날)", "tickers": "QQQ, ANT", "check": "QQQ $670 대형 하락 보험 만기 — 1분기 변동성 마무리 구간"},
    {"date": "2027-07-10", "cat": "정책·이슈", "imp": "🟡 중", "title": "미·중 무역 휴전 6개월 연장 만료", "tickers": "NVDA, QQQ", "check": "1월 10일에서 7월로 연장됨 (단, 미국 의회 칩 규제 법안 상시 주의)"},
]


# ==================== 계산 엔진 ====================
def bs_gamma(S, K, T, r, sigma):
    sigma = np.maximum(sigma, 1e-4)
    T = max(float(T), 1.0 / 365.0)
    sqrt_t = math.sqrt(T)
    d1 = (np.log(S / K) + (r + 0.5 * sigma**2) * T) / (sigma * sqrt_t)
    pdf = np.exp(-0.5 * d1**2) / math.sqrt(2.0 * math.pi)
    return pdf / (S * sigma * sqrt_t)


def get_dte(expiry_str: str) -> int:
    now = datetime.now(timezone.utc).date()
    exp_date = datetime.strptime(expiry_str, "%Y-%m-%d").date()
    return max((exp_date - now).days, 1)


def pick_short_and_long_expiries(expirations: list[str]):
    """단기(1~14일, 1~2주)와 중장기(25~90일, 1~3개월) 대표 만기 자동 선정"""
    if not expirations:
        return None, None
    now = datetime.now(timezone.utc).date()
    parsed = [(e, max((datetime.strptime(e, "%Y-%m-%d").date() - now).days, 1)) for e in expirations]
    parsed = [p for p in parsed if p[1] >= 1]
    if not parsed:
        return expirations[0], expirations[-1]

    # 단기: 4~14일 중 7~10일에 가장 가까운 만기, 없으면 21일 이내 가장 가까운 만기
    short_pool = [p for p in parsed if 3 <= p[1] <= 16]
    if short_pool:
        short_exp = min(short_pool, key=lambda x: abs(x[1] - 8))[0]
    else:
        short_exp = min(parsed, key=lambda x: abs(x[1] - 10))[0]

    # 중장기: 25~100일 중 45~55일에 가장 가까운 월물, 없으면 short보다 먼 만기
    long_pool = [p for p in parsed if 25 <= p[1] <= 105 and p[0] != short_exp]
    if long_pool:
        long_exp = min(long_pool, key=lambda x: abs(x[1] - 50))[0]
    else:
        far_pool = [p for p in parsed if p[0] != short_exp]
        long_exp = min(far_pool, key=lambda x: abs(x[1] - 50))[0] if far_pool else short_exp

    return short_exp, long_exp


def select_expirations_by_targets(expirations: list, targets: list, max_dte: int | None = None) -> list:
    if not expirations:
        return []
    now = datetime.now(timezone.utc).date()
    parsed = []
    for e in expirations:
        d = (datetime.strptime(e, "%Y-%m-%d").date() - now).days
        if d >= 0:
            parsed.append((e, max(d, 1)))
    if not parsed:
        return [expirations[0]]

    pool = [p for p in parsed if max_dte is None or p[1] <= max_dte]
    if not pool:
        pool = parsed[:2]

    chosen, chosen_set = [], set()
    for tgt in targets:
        best, best_diff = None, 1e9
        for e, d in pool:
            if e in chosen_set:
                continue
            if abs(d - tgt) < best_diff:
                best_diff = abs(d - tgt)
                best = e
        if best is not None:
            chosen.append(best)
            chosen_set.add(best)
    chosen.sort()
    return chosen if chosen else [pool[0][0]]


def _fetch_one_macro(spec: dict) -> dict:
    for sym in spec["tickers"]:
        try:
            hist = yf.Ticker(sym).history(period="5d")
            if hist is None or hist.empty:
                continue
            closes = hist["Close"].dropna()
            if closes.empty:
                continue
            val = float(closes.iloc[-1])
            prev = float(closes.iloc[-2]) if len(closes) >= 2 else val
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
            return {
                "key": spec["key"],
                "label": spec["label"],
                "ok": True,
                "val": val,
                "val_str": spec["fmt"].format(val),
                "chg_pct": chg_pct,
                "status": status,
                "level": level,
            }
        except Exception:
            continue
    return {"key": spec["key"], "label": spec["label"], "ok": False, "status": "⚪ 확인불가", "level": 0}


@st.cache_data(ttl=300, show_spinner=False)
def fetch_macro_alerts() -> list[dict]:
    with ThreadPoolExecutor(max_workers=4) as ex:
        return list(ex.map(_fetch_one_macro, MACRO_SPECS))


def _fetch_one_index(spec: dict) -> dict:
    for sym in spec["tickers"]:
        try:
            hist = yf.Ticker(sym).history(period="5d")
            if hist is None or hist.empty:
                continue
            closes = hist["Close"].dropna()
            if closes.empty:
                continue
            val = float(closes.iloc[-1])
            prev = float(closes.iloc[-2]) if len(closes) >= 2 else val
            chg_pct = ((val - prev) / prev * 100.0) if prev else 0.0
            return {
                "key": spec["key"],
                "label": spec["label"],
                "ok": True,
                "val": val,
                "val_str": spec["fmt"].format(val),
                "chg_pct": chg_pct,
                "last_date": str(closes.index[-1].date()),
            }
        except Exception:
            continue
    return {"key": spec["key"], "label": spec["label"], "ok": False}


@st.cache_data(ttl=300, show_spinner=False)
def fetch_market_indices() -> list[dict]:
    with ThreadPoolExecutor(max_workers=5) as ex:
        return list(ex.map(_fetch_one_index, INDEX_SPECS))


def _extract_news_item(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    content = item.get("content") if isinstance(item.get("content"), dict) else item
    title = content.get("title") or item.get("title")
    if not title:
        return None
    provider = content.get("provider")
    pub = provider.get("displayName") if isinstance(provider, dict) else (item.get("publisher") or "Yahoo Finance")
    url_obj = content.get("canonicalUrl") or content.get("clickThroughUrl")
    link = url_obj.get("url") if isinstance(url_obj, dict) else (item.get("link") or "")
    pub_date = str(content.get("pubDate") or "")[:10]
    return {"title": title, "publisher": pub, "link": link, "date": pub_date}


@st.cache_data(ttl=600, show_spinner=False)
def fetch_ticker_news(symbol: str, limit: int = 5) -> list[dict]:
    try:
        raw = yf.Ticker(symbol).news or []
        out = []
        for item in raw:
            parsed = _extract_news_item(item)
            if parsed:
                out.append(parsed)
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def compute_hv20(closes: pd.Series) -> float | None:
    closes = closes.dropna()
    if len(closes) < 6:
        return None
    log_ret = np.log(closes / closes.shift(1)).dropna().tail(20)
    if len(log_ret) < 5:
        return None
    return float(log_ret.std(ddof=1) * math.sqrt(252.0) * 100.0)


@st.cache_data(ttl=300, show_spinner=False)
def get_ticker_meta(symbol: str):
    try:
        tk = yf.Ticker(symbol)
        hist = tk.history(period="3mo")
        spot, prev_close = None, None
        try:
            fi = tk.fast_info
            spot = fi.get("lastPrice") or fi.get("last_price")
            prev_close = fi.get("previousClose") or fi.get("previous_close")
        except Exception:
            pass

        hv20, last_date = None, ""
        if hist is not None and not hist.empty:
            closes = hist["Close"].dropna()
            if not closes.empty:
                hv20 = compute_hv20(closes)
                last_date = str(closes.index[-1].date())
                if spot is None:
                    spot = float(closes.iloc[-1])
                if prev_close is None:
                    prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else spot

        if spot is None:
            return None

        expirations = list(tk.options) if tk.options else []
        chg_pct = ((spot - prev_close) / prev_close * 100.0) if prev_close else 0.0
        return {
            "symbol": symbol,
            "spot": float(spot),
            "prev_close": float(prev_close) if prev_close else float(spot),
            "chg_pct": float(chg_pct),
            "hv20": hv20,
            "last_date": last_date,
            "expirations": expirations,
        }
    except Exception:
        return None


@st.cache_data(ttl=300, show_spinner=False)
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


def prepare_expiry_df(spot: float, expiry: str, calls: pd.DataFrame, puts: pd.DataFrame):
    dte = get_dte(expiry)
    T = dte / 365.0
    r = 0.0425

    valid_ivs = pd.concat([
        calls.loc[calls["impliedVolatility"] > 0.05, "impliedVolatility"],
        puts.loc[puts["impliedVolatility"] > 0.05, "impliedVolatility"],
    ])
    fallback_iv = float(valid_ivs.median()) if len(valid_ivs) > 0 else 0.35
    holiday_fallback = len(valid_ivs) == 0

    c_sub = calls[["strike", "openInterest", "volume", "impliedVolatility"]].copy()
    p_sub = puts[["strike", "openInterest", "volume", "impliedVolatility"]].copy()
    c_sub["c_iv"] = np.where(c_sub["impliedVolatility"] > 0.05, c_sub["impliedVolatility"], fallback_iv)
    p_sub["p_iv"] = np.where(p_sub["impliedVolatility"] > 0.05, p_sub["impliedVolatility"], fallback_iv)

    c_sub = c_sub.groupby("strike", as_index=False).agg(c_oi=("openInterest", "sum"), c_vol=("volume", "sum"), c_iv=("c_iv", "mean"))
    p_sub = p_sub.groupby("strike", as_index=False).agg(p_oi=("openInterest", "sum"), p_vol=("volume", "sum"), p_iv=("p_iv", "mean"))

    df = pd.merge(c_sub, p_sub, on="strike", how="outer").fillna(0.0).sort_values("strike")
    df["c_iv"] = np.where(df["c_iv"] > 0.05, df["c_iv"], fallback_iv)
    df["p_iv"] = np.where(df["p_iv"] > 0.05, df["p_iv"], fallback_iv)

    c_gam = bs_gamma(spot, df["strike"].values, T, r, df["c_iv"].values)
    p_gam = bs_gamma(spot, df["strike"].values, T, r, df["p_iv"].values)
    df["c_gex"] = c_gam * df["c_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
    df["p_gex"] = -p_gam * df["p_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
    df["net_gex"] = df["c_gex"] + df["p_gex"]
    return df, dte, T, holiday_fallback


def find_zero_gamma(spot: float, expiry_slices: list) -> float | None:
    if not expiry_slices:
        return None
    r = 0.0425
    grid = np.linspace(spot * 0.72, spot * 1.28, 61)
    s_col = grid[:, None]
    total_curve = np.zeros(len(grid))

    for T, near in expiry_slices:
        if near.empty:
            continue
        k_row = near["strike"].values[None, :]
        coi = near["c_oi"].values[None, :]
        poi = near["p_oi"].values[None, :]
        civ = near["c_iv"].values[None, :]
        piv = near["p_iv"].values[None, :]
        total_curve += np.sum(bs_gamma(s_col, k_row, T, r, civ) * coi - bs_gamma(s_col, k_row, T, r, piv) * poi, axis=1)

    zg, best_dist = None, 1e9
    for i in range(len(grid) - 1):
        v1, v2 = total_curve[i], total_curve[i + 1]
        if v1 == 0:
            cand = float(grid[i])
        elif v1 * v2 < 0:
            cand = float(grid[i] + abs(v1) / (abs(v1) + abs(v2)) * (grid[i + 1] - grid[i]))
        else:
            continue
        if abs(cand - spot) < best_dist:
            best_dist = abs(cand - spot)
            zg = cand
    return zg


def extract_walls(spot: float, agg_df: pd.DataFrame, wide: bool = False):
    lo_mult, hi_mult = (0.62, 1.38) if wide else (0.75, 1.25)
    near = agg_df[(agg_df["strike"] >= spot * lo_mult) & (agg_df["strike"] <= spot * hi_mult)].copy()
    if near.empty:
        near = agg_df.copy()

    # 천장(저항): 현재가 위쪽(97% 이상)에서 가장 두꺼운 콜 매물대
    up_zone = near[near["strike"] >= spot * 0.97]
    if not up_zone.empty and up_zone["c_oi"].max() > 0:
        if wide:
            call_wall = float(up_zone.loc[up_zone["c_oi"].idxmax(), "strike"])
        else:
            call_wall = float(up_zone.loc[up_zone["c_gex"].idxmax(), "strike"]) if up_zone["c_gex"].max() > 0 else float(up_zone.loc[up_zone["c_oi"].idxmax(), "strike"])
    else:
        call_wall = float(near.loc[near["c_oi"].idxmax(), "strike"]) if near["c_oi"].max() > 0 else spot

    # 바닥(지지): 현재가 아래쪽(103% 이하)에서 가장 두꺼운 풋 매물대
    dn_zone = near[near["strike"] <= spot * 1.03]
    if not dn_zone.empty and dn_zone["p_oi"].max() > 0:
        if wide:
            put_wall = float(dn_zone.loc[dn_zone["p_oi"].idxmax(), "strike"])
        else:
            put_wall = float(dn_zone.loc[dn_zone["p_gex"].idxmin(), "strike"]) if dn_zone["p_gex"].min() < 0 else float(dn_zone.loc[dn_zone["p_oi"].idxmax(), "strike"])
    else:
        put_wall = float(near.loc[near["p_oi"].idxmax(), "strike"]) if near["p_oi"].max() > 0 else spot

    # 2차 저항 / 2차 바닥 (초보자용 보조 가격대)
    up2 = up_zone[up_zone["strike"] > call_wall]
    ceil2 = float(up2.loc[up2["c_oi"].idxmax(), "strike"]) if not up2.empty and up2["c_oi"].max() > 0 else None
    dn2 = dn_zone[dn_zone["strike"] < put_wall]
    floor2 = float(dn2.loc[dn2["p_oi"].idxmax(), "strike"]) if not dn2.empty and dn2["p_oi"].max() > 0 else None

    return call_wall, put_wall, ceil2, floor2, near


@st.cache_data(ttl=300, show_spinner=False)
def analyze_horizon(symbol: str, spot: float, expiry: str, wide: bool = False):
    calls, puts = fetch_option_chain(symbol, expiry)
    df, dte, T, hf = prepare_expiry_df(spot, expiry, calls, puts)
    call_wall, put_wall, ceil2, floor2, near = extract_walls(spot, df, wide=wide)
    zg = find_zero_gamma(spot, [(T, near)])

    atm_rows = near.iloc[(near["strike"] - spot).abs().argsort()[:2]]
    atm_iv = float(np.mean([atm_rows["c_iv"].mean(), atm_rows["p_iv"].mean()]))
    em_dollar = spot * atm_iv * math.sqrt(T)
    em_pct = (em_dollar / spot) * 100.0

    # 중심가(Max Pain)
    k_arr = near["strike"].values
    coi_arr, poi_arr = near["c_oi"].values, near["p_oi"].values
    payouts = [float(np.sum(np.maximum(kt - k_arr, 0.0) * coi_arr) + np.sum(np.maximum(k_arr - kt, 0.0) * poi_arr)) for kt in k_arr]
    center_price = float(k_arr[int(np.argmin(payouts))]) if payouts else spot

    tot_c_vol, tot_p_vol = float(df["c_vol"].sum()), float(df["p_vol"].sum())
    tot_c_oi, tot_p_oi = float(df["c_oi"].sum()), float(df["p_oi"].sum())
    vol_pc = (tot_p_vol / tot_c_vol) if tot_c_vol > 0 else 0.0
    oi_pc = (tot_p_oi / tot_c_oi) if tot_c_oi > 0 else 0.0

    # 돌파 여부 체크 (천장이 현재가보다 낮으면 예상 상단을 1차 상단으로 안내)
    breakout = spot > call_wall * 1.01
    eff_high = max(call_wall, round(spot + em_dollar, 1)) if breakout else call_wall
    eff_low = min(put_wall, round(spot - em_dollar, 1)) if spot < put_wall * 0.99 else put_wall

    return {
        "expiry": expiry,
        "dte": dte,
        "atm_iv": atm_iv * 100.0,
        "em_pct": em_pct,
        "em_low": spot - em_dollar,
        "em_high": spot + em_dollar,
        "ceil": call_wall,
        "ceil2": ceil2,
        "floor": put_wall,
        "floor2": floor2,
        "eff_high": eff_high,
        "eff_low": eff_low,
        "breakout": breakout,
        "alert_line": zg,
        "center": center_price,
        "net_gex": float(df["net_gex"].sum()),
        "vol_pc": vol_pc,
        "oi_pc": oi_pc,
        "tot_oi": int(tot_c_oi + tot_p_oi),
        "tot_vol": int(tot_c_vol + tot_p_vol),
        "near_df": near,
        "holiday_fallback": hf,
    }


@st.cache_data(ttl=300, show_spinner=False)
def analyze_term_structure(symbol: str, spot: float, expirations: tuple):
    term_exps = select_expirations_by_targets(list(expirations), [3, 10, 20, 35, 55, 85], max_dte=120)
    rows = []
    for exp in term_exps:
        try:
            r = analyze_horizon(symbol, spot, exp, wide=False)
            rows.append({
                "만기일": exp,
                "남은일(D)": r["dte"],
                "예상 변동폭(%)": round(r["em_pct"], 1),
                "예상 박스권($)": f"${r['em_low']:,.1f} – ${r['em_high']:,.1f}",
                "바닥(지지)": round(r["floor"], 1),
                "천장(저항)": round(r["ceil"], 1),
                "변동성 IV(%)": round(r["atm_iv"], 1),
                "거래 P/C": round(r["vol_pc"], 2),
                "누적 P/C": round(r["oi_pc"], 2),
                "심리": sentiment_label(r["oi_pc"]),
            })
        except Exception:
            continue
    return pd.DataFrame(rows)


# ==================== 쉬운 한글 해석 함수 ====================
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


def make_plain_comment(symbol: str, spot: float, short_r: dict, long_r: dict, hv20: float | None) -> str:
    parts = []
    # 1) 단기 위치 설명
    s_cw_gap = (short_r["ceil"] - spot) / spot * 100.0
    if short_r["breakout"]:
        parts.append(
            f"**{symbol}(${spot:,.2f})**은 기존 단기 저항(${short_r['ceil']:,.1f})을 이미 뚫고 올라간 상태입니다. "
            f"단기 예상 상단은 **${short_r['em_high']:,.1f}**, 되밀릴 때 1차 지지 바닥은 **${short_r['ceil']:,.1f} → ${short_r['floor']:,.1f}**입니다."
        )
    elif s_cw_gap <= 2.0:
        parts.append(
            f"**{symbol}(${spot:,.2f})**은 단기 천장(**${short_r['ceil']:,.1f}**) 바로 아래({s_cw_gap:+.1f}%)에 바짝 붙어 있습니다. "
            f"지금 추격 매수하기보다 분할 익절이나 돌파 확인이 유리한 자리입니다."
        )
    else:
        parts.append(
            f"**{symbol}(${spot:,.2f})**은 단기 박스권(**${short_r['floor']:,.1f} – ${short_r['ceil']:,.1f}**) 안에서 움직이고 있습니다. "
            f"위쪽 단기 천장까지 **{s_cw_gap:+.1f}%** 여유가 있습니다."
        )

    # 2) 주의선 & 중장기 바닥 설명
    al = short_r["alert_line"] or long_r["alert_line"]
    if al is not None:
        al_gap = (al - spot) / spot * 100.0
        if spot < al:
            parts.append(f"⚠️ 현재가가 하락 주의선(**${al:,.1f}**) 아래에 있어 평소보다 위아래 흔들림이 크게 나올 수 있습니다.")
        else:
            parts.append(f"아래쪽 **${al:,.1f}({al_gap:+.1f}%)** 선이 깨지지 않으면 급락 위험은 제한적입니다.")

    parts.append(
        f"1–3개월 **중장기 큰 바닥은 ${long_r['floor']:,.1f}**, **큰 천장은 ${long_r['ceil']:,.1f}**이며, "
        f"중장기 큰손 심리는 **{sentiment_label(long_r['oi_pc'])}** 상태입니다."
    )
    return " ".join(parts)


def _scan_one_ticker(symbol: str):
    meta = get_ticker_meta(symbol)
    if not meta or not meta["expirations"]:
        return {"symbol": symbol, "ok": False}

    spot = meta["spot"]
    hv20 = meta["hv20"]
    s_exp, l_exp = pick_short_and_long_expiries(meta["expirations"])
    try:
        short_r = analyze_horizon(symbol, spot, s_exp, wide=False)
        long_r = analyze_horizon(symbol, spot, l_exp, wide=True) if l_exp != s_exp else short_r
    except Exception:
        return {"symbol": symbol, "ok": False}

    alert_line = short_r["alert_line"] or long_r["alert_line"]
    alert_gap = ((alert_line - spot) / spot * 100.0) if alert_line is not None else None
    st_badge = status_label(spot, short_r["ceil"], alert_line, short_r["net_gex"])

    plan = TARGET_PLANS.get(symbol, {})
    t1 = plan.get("t1")
    t1_gap = ((t1 - spot) / spot * 100.0) if t1 else None

    return {
        "symbol": symbol,
        "ok": True,
        "spot": spot,
        "chg_pct": meta["chg_pct"],
        "hv20": hv20,
        "status": st_badge,
        "short": short_r,
        "long": long_r,
        "alert_line": alert_line,
        "alert_gap": alert_gap,
        "sentiment_short": sentiment_label(short_r["oi_pc"]),
        "sentiment_long": sentiment_label(long_r["oi_pc"]),
        "vol_temp": vol_temp_label(long_r["atm_iv"], hv20),
        "t1": t1,
        "t1_gap": t1_gap,
    }


@st.cache_data(ttl=600, show_spinner=False)
def scan_core_tickers():
    with ThreadPoolExecutor(max_workers=4) as ex:
        return list(ex.map(_scan_one_ticker, CORE_TICKERS))


def get_calendar_rows():
    today_kst = datetime.now(KST).date()
    rows = []
    for ev in EVENT_CALENDAR:
        diff = (datetime.strptime(ev["date"], "%Y-%m-%d").date() - today_kst).days
        dday = f"D-{diff}" if diff > 0 else ("🔥 오늘" if diff == 0 else f"종료({abs(diff)}일전)")
        rows.append({**ev, "diff": diff, "dday": dday})
    rows.sort(key=lambda x: x["date"])
    return rows


def build_easy_briefing(indices: list[dict], macros: list[dict], scan_rows: list[dict], cal_rows: list[dict]) -> str:
    now_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    valid_idx = [x for x in indices if x.get("ok")]
    t_date = valid_idx[0]["last_date"] if valid_idx else "최신 마감"
    valid_scan = [r for r in scan_rows if r.get("ok")]
    qqq = next((r for r in valid_scan if r["symbol"] == "QQQ"), None)
    stocks = [r for r in valid_scan if r["symbol"] != "QQQ"]

    lines = [
        f"📌 [미국장 마감 쉬운 가격 지도 | {t_date} 마감 기준]",
        "",
        "1️⃣ 미국 시장 마감",
    ]
    for x in valid_idx:
        lines.append(f" · {x['label']}: {x['val_str']} ({x['chg_pct']:+.2f}%)")

    lines.append("")
    lines.append("2️⃣ 시장 위험 신호등 (거시 4대 지표)")
    for m in macros:
        if m.get("ok"):
            lines.append(f" · {m['status']} {m['label']}: {m['val_str']} ({m['chg_pct']:+.2f}%)")

    if qqq:
        al_s = f"${qqq['alert_line']:,.1f} ({qqq['alert_gap']:+.1f}%)" if qqq["alert_line"] else "없음"
        lines.append("")
        lines.append("3️⃣ 나스닥(QQQ) 핵심 구간")
        lines.append(
            f" · 상태: {qqq['status']} | 현재가 ${qqq['spot']:,.2f} ({qqq['chg_pct']:+.2f}%)"
        )
        lines.append(
            f" · 단기(1–2주): 바닥 ${qqq['short']['floor']:,.1f} – 천장 ${qqq['short']['ceil']:,.1f} / 하락 주의선 {al_s}"
        )
        lines.append(
            f" · 중장기(1–3개월): 큰 바닥 ${qqq['long']['floor']:,.1f} – 큰 천장 ${qqq['long']['ceil']:,.1f} ({qqq['sentiment_long']})"
        )

    lines.append("")
    lines.append("4️⃣ 관심 종목별 단기 · 중장기 바닥 & 천장")
    for r in stocks:
        al_txt = f"주의선 ${r['alert_line']:,.1f}" if r["alert_line"] else "주의선 —"
        lines.append(
            f" · {r['symbol']} ${r['spot']:,.2f}({r['chg_pct']:+.1f}%) [{r['status']}] "
            f"| 단기 ${r['short']['floor']:,.0f}–${r['short']['ceil']:,.0f} "
            f"| 중장기 ${r['long']['floor']:,.0f}–${r['long']['ceil']:,.0f} ({al_txt})"
        )

    lines.append("")
    lines.append("5️⃣ 곧 다가오는 주요 일정 (10일 이내)")
    soon = [c for c in cal_rows if 0 <= c["diff"] <= 10]
    if soon:
        for c in soon:
            lines.append(f" · [{c['dday']} · {c['date']}] {c['title']} ({c['tickers']})")
    else:
        lines.append(" · 10일 이내 큰 일정 없음")

    lines.append("")
    lines.append(f"(업데이트: {now_str} KST · 투자 판단 참고용)")
    return "\n".join(lines)


def build_dual_channel_chart(symbol: str, spot: float, short_r: dict, long_r: dict, show_plan: bool):
    """단기(1~2주)와 중장기(1~3개월) 바닥·천장·박스권을 위아래 두 줄로 시각화"""
    fig = go.Figure()

    # 배경 박스권 음영 (정상 주행 범위)
    fig.add_shape(
        type="rect", x0=short_r["em_low"], x1=short_r["em_high"], y0=0.78, y1=1.22,
        fillcolor="rgba(56, 189, 248, 0.25)", line=dict(color="rgba(56, 189, 248, 0.7)", width=1),
    )
    fig.add_shape(
        type="rect", x0=long_r["em_low"], x1=long_r["em_high"], y0=-0.22, y1=0.22,
        fillcolor="rgba(168, 85, 247, 0.25)", line=dict(color="rgba(168, 85, 247, 0.7)", width=1),
    )

    # 현재가 수직 기준선
    fig.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", line_width=2)

    pts = [
        # 단기 (y=1)
        (short_r["floor"], 1.0, f"단기바닥<br>${short_r['floor']:,.1f}", "#22c55e", "diamond", "bottom center"),
        (short_r["ceil"], 1.0, f"단기천장<br>${short_r['ceil']:,.1f}", "#ef4444", "diamond", "top center"),
        # 중장기 (y=0)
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
        fig.add_trace(go.Scatter(
            x=[x], y=[y], mode="markers+text",
            marker=dict(size=13, color=col, symbol=sym, line=dict(width=1.5, color="#0f172a")),
            text=[txt], textposition=pos,
            hovertemplate=f"{txt.replace('<br>', ': ')}<extra></extra>",
            showlegend=False,
        ))

    # 현재가 점 표시
    fig.add_trace(go.Scatter(
        x=[spot, spot], y=[1.0, 0.0], mode="markers",
        marker=dict(size=11, color="#f8fafc", line=dict(width=2, color="#0f172a")),
        hovertemplate=f"현재가: ${spot:,.2f}<extra></extra>",
        showlegend=False,
    ))

    fig.update_layout(
        title=f"{symbol} 단기(파랑) vs 중장기(보라) 가격 지도 — 현재가 ${spot:,.2f}",
        height=310,
        margin=dict(l=10, r=10, t=48, b=20),
        yaxis=dict(
            tickmode="array",
            tickvals=[0.0, 1.0],
            ticktext=[f"중장기<br>({long_r['dte']}일)", f"단기<br>({short_r['dte']}일)"],
            range=[-0.65, 1.65],
            showgrid=False,
        ),
        xaxis=dict(title="가격 ($)"),
        template="plotly_dark",
    )
    return fig


# ==================== 메인 앱 UI ====================
h1, h2 = st.columns([4, 1])
h1.title("🗺️ 미국주식 쉬운 가격 지도")
if h2.button("🔄 새로고침", use_container_width=True):
    st.cache_data.clear()
    st.rerun()
st.caption("옵션 시장의 큰손 자금으로 보는 단기(1–2주) · 중장기(1–3개월) 바닥 · 천장 · 박스권")

# 1. 거시 4대 위험 신호등
macro_data = fetch_macro_alerts()
danger_cnt = sum(1 for m in macro_data if m.get("ok") and m["level"] == 2)
warn_cnt = sum(1 for m in macro_data if m.get("ok") and m["level"] == 1)

m_cols = st.columns(4)
for idx, m in enumerate(macro_data):
    if m.get("ok"):
        m_cols[idx].metric(f"{m['status'][:2]} {m['label']}", m["val_str"], f"{m['chg_pct']:+.1f}%", delta_color="inverse")
    else:
        m_cols[idx].metric(m["label"], "—", "확인불가")

# 2. 9종목 통합 스캔 + 나스닥(QQQ) 마스터 신호등
with st.spinner("시장 신호등과 9개 종목 단기·중장기 가격 지도 불러오는 중..."):
    scan_results = scan_core_tickers()

qqq = next((r for r in scan_results if r["symbol"] == "QQQ" and r.get("ok")), None)
if qqq:
    al_txt = f"${qqq['alert_line']:,.1f} ({qqq['alert_gap']:+.1f}%)" if qqq["alert_line"] else "—"
    msg = (
        f"**나스닥(QQQ) 시장 신호등: {qqq['status']}** | 현재가 **${qqq['spot']:,.2f}** ({qqq['chg_pct']:+.2f}%)  \n"
        f"단기 박스권 **${qqq['short']['floor']:,.0f} – ${qqq['short']['ceil']:,.0f}** · "
        f"중장기 **${qqq['long']['floor']:,.0f} – ${qqq['long']['ceil']:,.0f}** · "
        f"하락 주의선 **{al_txt}**"
    )
    if qqq["status"].startswith("🔴"):
        st.error("🚨 " + msg)
    elif qqq["status"].startswith("🟠"):
        st.warning(msg)
    else:
        st.success(msg)

cal_rows = get_calendar_rows()
tab1, tab2, tab3, tab4 = st.tabs(["🗺️ 9종목 한눈에", "🔍 종목 검색 · 가격지도", "📰 쉬운 마감 브리핑", "📅 주요 일정"])

# ==================== TAB 1: 9종목 한눈에 ====================
with tab1:
    valid_rows = [r for r in scan_results if r.get("ok")]
    c_warn = sum(1 for r in valid_rows if r["status"].startswith("🔴"))
    c_top = sum(1 for r in valid_rows if r["status"].startswith("🟠") or r["status"].startswith("🚀"))
    c_safe = sum(1 for r in valid_rows if r["status"].startswith("🟢"))

    k1, k2, k3 = st.columns(3)
    k1.metric("🟢 안정 박스권", f"{c_safe}종목", "무난한 구간")
    k2.metric("🟠 천장근처·돌파", f"{c_top}종목", "추격 주의 구간")
    k3.metric("🔴 흔들림 주의", f"{c_warn}종목", "주의선 이탈")

    rows_ui = []
    for r in valid_rows:
        al_str = f"${r['alert_line']:,.1f} ({r['alert_gap']:+.1f}%)" if r["alert_line"] is not None else "—"
        s_ceil_str = f"${r['short']['ceil']:,.1f}*" if r["short"]["breakout"] else f"${r['short']['ceil']:,.1f}"
        rows_ui.append({
            "종목": r["symbol"],
            "현재 상태": r["status"],
            "현재가($)": round(r["spot"], 2),
            "등락": f"{r['chg_pct']:+.1f}%",
            "단기 바닥–천장 (1–2주)": f"${r['short']['floor']:,.1f} – {s_ceil_str}",
            "중장기 바닥–천장 (1–3개월)": f"${r['long']['floor']:,.1f} – ${r['long']['ceil']:,.1f}",
            "깨지면 주의 (경보선)": al_str,
            "큰손 심리": r["sentiment_long"],
        })

    if rows_ui:
        st.dataframe(pd.DataFrame(rows_ui), use_container_width=True, hide_index=True)
        st.caption("※ 천장 옆 `*` 표시는 이미 기존 저항을 뚫고 올라간 신고가·돌파 구간입니다. `🔍 종목 검색` 탭에서 상세 가격 지도를 보세요.")

        # 한눈에 보는 안전거리 (하락 주의선까지 남은 여유 %)
        buf_rows = [r for r in valid_rows if r["alert_gap"] is not None]
        if buf_rows:
            bdf = pd.DataFrame(buf_rows).sort_values("alert_gap", ascending=False)
            b_cols = ["#ef4444" if g > 0 else ("#f59e0b" if g > -6.0 else "#22c55e") for g in bdf["alert_gap"]]
            fig_b = go.Figure(go.Bar(
                x=bdf["symbol"], y=bdf["alert_gap"], marker_color=b_cols,
                text=[f"{g:+.1f}%" for g in bdf["alert_gap"]], textposition="outside",
            ))
            fig_b.add_hline(y=0, line_color="#f8fafc", line_width=1.5)
            fig_b.add_hline(y=-5.0, line_dash="dot", line_color="#f59e0b", annotation_text="주의선 -5%")
            fig_b.update_layout(
                title="하락 주의선까지 남은 안전거리 (%) — 아래로 길수록 안전 쿠션이 두꺼움",
                height=280, margin=dict(l=12, r=12, t=45, b=20),
                yaxis_title="주의선까지 거리 (%)", template="plotly_dark",
            )
            st.plotly_chart(fig_b, use_container_width=True)

# ==================== TAB 2: 종목 검색 · 쉬운 가격 지도 ====================
with tab2:
    if "selected_ticker" not in st.session_state:
        st.session_state.selected_ticker = "NVDA"

    b_cols = st.columns(5)
    for idx, t in enumerate(CORE_TICKERS):
        if b_cols[idx % 5].button(
            t, key=f"tk_{t}", use_container_width=True,
            type="primary" if st.session_state.selected_ticker == t else "secondary",
        ):
            st.session_state.selected_ticker = t

    sc1, sc2 = st.columns([3, 1])
    typed = sc1.text_input(
        "미국 티커 검색", value=st.session_state.selected_ticker,
        label_visibility="collapsed", placeholder="미국 주식 티커 입력 (예: TSLA, AAPL, AVGO, SPY)",
    ).strip().upper()
    if sc2.button("🔍 검색", use_container_width=True) and typed:
        st.session_state.selected_ticker = typed

    ticker = typed if typed else st.session_state.selected_ticker

    with st.spinner(f"{ticker} 단기·중장기 가격 지도 계산 중..."):
        meta = get_ticker_meta(ticker)

    if not meta:
        st.error(f"'{ticker}' 종목을 찾을 수 없습니다. 미국 상장 티커(예: NVDA, TSLA, SPY)로 입력해 주세요.")
        st.stop()

    spot, chg_pct, hv20, expirations = meta["spot"], meta["chg_pct"], meta["hv20"], meta["expirations"]
    if not expirations:
        st.warning(f"{ticker}은(는) 옵션 데이터가 없어 가격 지도를 그릴 수 없습니다.")
        st.stop()

    s_exp, l_exp = pick_short_and_long_expiries(expirations)
    short_r = analyze_horizon(ticker, spot, s_exp, wide=False)
    long_r = analyze_horizon(ticker, spot, l_exp, wide=True) if l_exp != s_exp else short_r

    alert_line = short_r["alert_line"] or long_r["alert_line"]
    st_badge = status_label(spot, short_r["ceil"], alert_line, short_r["net_gex"])

    # 상단 핵심 헤더 + 옵션 토글
    top_a, top_b, top_c = st.columns(3)
    top_a.metric(f"{ticker} 현재가", f"${spot:,.2f}", f"{chg_pct:+.2f}%")
    top_b.metric("현재 위치 상태", st_badge, vol_temp_label(long_r["atm_iv"], hv20))
    top_c.metric("큰손 시장 심리", sentiment_label(long_r["oi_pc"]), f"중장기 기준 ({l_exp})")

    # 3초 자동 쉬운 해설 박스
    plain_msg = make_plain_comment(ticker, spot, short_r, long_r, hv20)
    if st_badge.startswith("🔴"):
        st.error("💡 **3초 요약:** " + plain_msg)
    elif st_badge.startswith("🟠") or st_badge.startswith("🚀"):
        st.warning("💡 **3초 요약:** " + plain_msg)
    else:
        st.success("💡 **3초 요약:** " + plain_msg)

    # 단기 vs 중장기 핵심 가격 카드 (초보자용 핵심!)
    col_s, col_l = st.columns(2)
    with col_s:
        st.markdown(f"#### ⚡ 단기 가격표 *(기준: {short_r['expiry']} · {short_r['dte']}일)*")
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
        st.markdown(f"#### 🏔️ 중장기 가격표 *(기준: {long_r['expiry']} · {long_r['dte']}일)*")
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

    # 개인 매도계획 / 전문가 차트 토글 (지인 공유 시 깔끔하게 숨김)
    opt_c1, opt_c2 = st.columns(2)
    show_plan = opt_c1.checkbox("🎯 내 목표 매도가 표시 (개인용)", value=False)
    show_pro = opt_c2.checkbox("🔧 전문가 상세 차트 보기 (옵션 벽·IV)", value=False)

    if show_plan and ticker in TARGET_PLANS:
        plan = TARGET_PLANS[ticker]
        t1_txt = f"1차 ${plan['t1']} ({plan['q1']}주)" if plan["t1"] else "1차 없음"
        t2_txt = f"2차 ${plan['t2']} ({plan['q2']}주)" if plan["t2"] else "2차 없음"
        st.info(f"🎯 **내 분할 매도 계획 ({ticker}):** {t1_txt} · {t2_txt} | 메모: {plan['note']}")

    # 핵심 시각화: 단기 vs 중장기 이중 가격 지도
    st.plotly_chart(build_dual_channel_chart(ticker, spot, short_r, long_r, show_plan), use_container_width=True)

    # 기간별 예상 박스권 요약표 (초보자도 기간별 범위 한눈에 확인)
    term_df = analyze_term_structure(ticker, spot, tuple(expirations))
    if not term_df.empty:
        st.markdown("##### 📆 기간별 예상 박스권 · 바닥 · 천장 한눈에 보기")
        easy_term = term_df[["만기일", "남은일(D)", "예상 박스권($)", "바닥(지지)", "천장(저항)", "심리"]]
        st.dataframe(easy_term, use_container_width=True, hide_index=True)

    # 전문가 상세 보기 (체크박스 켤 때만 표시)
    if show_pro:
        st.divider()
        st.subheader("🔧 전문가 상세 분석 (매물대 · 감마 · 변동성)")
        pro_exp = st.selectbox("상세 차트 만기 선택", expirations, index=expirations.index(l_exp) if l_exp in expirations else 0)
        pro_r = analyze_horizon(ticker, spot, pro_exp, wide=False)
        vdf = pro_r["near_df"]
        vdf = vdf[(vdf["strike"] >= spot * 0.80) & (vdf["strike"] <= spot * 1.20)]

        fig_oi = go.Figure()
        fig_oi.add_trace(go.Bar(x=vdf["strike"], y=vdf["c_oi"], name="위쪽 저항 매물(콜)", marker_color="#ef4444"))
        fig_oi.add_trace(go.Bar(x=vdf["strike"], y=-vdf["p_oi"], name="아래쪽 지지 매물(풋)", marker_color="#22c55e"))
        fig_oi.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", annotation_text=f"현재가 ${spot:.1f}")
        fig_oi.update_layout(
            title=f"{ticker} ({pro_exp}) 가격대별 저항(위) · 지지(아래) 매물 벽",
            barmode="relative", height=300, margin=dict(l=12, r=12, t=42, b=20),
            xaxis_title="가격 ($)", yaxis_title="계약 수", legend=dict(orientation="h", y=1.1),
            template="plotly_dark",
        )
        st.plotly_chart(fig_oi, use_container_width=True)

        if not term_df.empty and len(term_df) >= 2:
            fig_iv = go.Figure(go.Scatter(
                x=term_df["만기일"], y=term_df["변동성 IV(%)"],
                mode="lines+markers+text", text=[f"{v:.1f}%" for v in term_df["변동성 IV(%)"]],
                textposition="top center", line=dict(color="#38bdf8", width=3),
            ))
            if hv20 is not None:
                fig_iv.add_hline(y=hv20, line_dash="dash", line_color="#f59e0b", annotation_text=f"최근 20일 실제 변동성({hv20:.1f}%)")
            fig_iv.update_layout(
                title=f"{ticker} 기간별 예상 변동성 (급등 구간 = 실적·대형 이벤트)",
                height=260, margin=dict(l=12, r=12, t=42, b=20), template="plotly_dark",
            )
            st.plotly_chart(fig_iv, use_container_width=True)

    with st.expander("📖 처음 보는 분을 위한 10초 설명"):
        st.markdown(
            """
            - **🔴 천장 (저항가):** 주가가 여기까지 오르면 팔려는 물량이 쏟아져 막히기 쉬운 가격입니다.
            - **🟢 바닥 (지지가):** 주가가 떨어질 때 큰손들이 받쳐주며 버티기 쉬운 방어선입니다.
            - **📦 예상 박스권:** 옵션 시장이 예상한 정상 주행 범위(약 68% 확률)입니다.
            - **⚠️ 하락 주의선:** 이 가격 아래로 깨지면 평소보다 출렁임이 훨씬 거칠어질 수 있는 경보선입니다.
            - **🟣 세력 중심가:** 만기일이 다가올수록 주가가 자석처럼 끌려가기 쉬운 평균 가격대입니다.
            """
        )

# ==================== TAB 3: 쉬운 마감 브리핑 ====================
with tab3:
    st.subheader("📰 미국장 마감 쉬운 브리핑")
    indices = fetch_market_indices()
    i_cols = st.columns(len(indices))
    for i, item in enumerate(indices):
        if item.get("ok"):
            i_cols[i].metric(item["label"], item["val_str"], f"{item['chg_pct']:+.2f}%")
        else:
            i_cols[i].metric(item["label"], "—", "확인불가")

    st.markdown("##### 📋 단톡방·메모장 복사용 마감 요약 (우측 상단 복사 버튼)")
    st.code(build_easy_briefing(indices, macro_data, scan_results, cal_rows), language="text")

    st.markdown("##### 🗞️ 종목별 최신 영문 뉴스 헤드라인")
    ntk = st.selectbox("뉴스 볼 종목", CORE_TICKERS, index=1, key="news_v5")
    news_list = fetch_ticker_news(ntk, limit=5)
    if news_list:
        for n in news_list:
            dtag = f"`{n['date']}` " if n["date"] else ""
            if n["link"]:
                st.markdown(f"- {dtag}**[{n['title']}]({n['link']})** *(출처: {n['publisher']})*")
            else:
                st.markdown(f"- {dtag}**{n['title']}** *(출처: {n['publisher']})*")
    else:
        st.caption("현재 조회되는 최신 뉴스가 없습니다.")

# ==================== TAB 4: 주요 일정 ====================
with tab4:
    st.subheader("📅 앞으로 꼭 봐야 할 주요 경제 · 실적 일정")
    st.caption("미국 현지 날짜 기준 · 한국시간(KST) D-Day 자동 표시")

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
