import math
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

st.set_page_config(
    page_title="옵션 감마 채널 레이더",
    page_icon="📡",
    layout="centered",
)

# 사용자 보유 8종목 + QQQ 기본 프리셋 및 1·2차 목표 매도가
CORE_TICKERS = ["QQQ", "GOOGL", "ANT", "SPCX", "PLTR", "ANET", "NVDA", "AMZN", "META"]
TARGET_PLANS = {
    "GOOGL": {"t1": 293.0, "q1": 150, "t2": 300.0, "q2": 150, "note": "단일 비중 축소 1순위"},
    "ANT": {"t1": 158.0, "q1": 100, "t2": 164.0, "q2": 80, "note": "1/5 락업 전 원금 회수"},
    "SPCX": {"t1": 156.0, "q1": 50, "t2": 160.0, "q2": 50, "note": "$160 콜월 절반 축소"},
    "PLTR": {"t1": 210.0, "q1": 50, "t2": 220.0, "q2": 50, "note": "2월 실적 IV 절벽 유의"},
    "ANET": {"t1": 237.5, "q1": 40, "t2": 250.0, "q2": 30, "note": "옵션 유동성 얇음 ($220 지지)"},
    "AMZN": {"t1": 276.0, "q1": 50, "t2": 285.0, "q2": 50, "note": "$275 콜월 소량 트림"},
    "META": {"t1": 748.0, "q1": 20, "t2": None, "q2": 0, "note": "감마 쿠션 최상, 코어 유지"},
    "NVDA": {"t1": None, "q1": 0, "t2": 152.5, "q2": 50, "note": "코어 유지 ($134 이탈 감시)"},
}


def bs_gamma(S, K, T, r, sigma):
    sigma = np.maximum(sigma, 1e-4)
    T = max(T, 1.0 / 365.0)
    d1 = (np.log(S / K) + (r + 0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
    pdf = np.exp(-0.5 * d1**2) / np.sqrt(2.0 * np.pi)
    return pdf / (S * sigma * np.sqrt(T))


@st.cache_data(ttl=300, show_spinner=False)
def get_ticker_meta(symbol: str):
    tk = yf.Ticker(symbol)
    spot = None
    prev_close = None
    try:
        fi = tk.fast_info
        spot = fi.get("lastPrice") or fi.get("last_price")
        prev_close = fi.get("previousClose") or fi.get("previous_close")
    except Exception:
        pass

    if spot is None or prev_close is None:
        hist = tk.history(period="5d")
        if hist.empty:
            return None
        spot = float(hist["Close"].iloc[-1])
        prev_close = float(hist["Close"].iloc[-2]) if len(hist) >= 2 else spot

    expirations = list(tk.options) if tk.options else []
    chg_pct = ((spot - prev_close) / prev_close * 100.0) if prev_close else 0.0
    return {
        "spot": float(spot),
        "prev_close": float(prev_close),
        "chg_pct": float(chg_pct),
        "expirations": expirations,
    }


@st.cache_data(ttl=300, show_spinner=False)
def fetch_option_chain(symbol: str, expiry: str):
    tk = yf.Ticker(symbol)
    chain = tk.option_chain(expiry)
    calls = chain.calls.copy()
    puts = chain.puts.copy()
    for df in (calls, puts):
        for col in ("openInterest", "volume", "impliedVolatility", "strike"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    return calls, puts


def analyze_chain(spot: float, expiry: str, calls: pd.DataFrame, puts: pd.DataFrame):
    now = datetime.now(timezone.utc).date()
    exp_date = datetime.strptime(expiry, "%Y-%m-%d").date()
    dte = max((exp_date - now).days, 1)
    T = dte / 365.0
    r = 0.0425

    # 휴장일·저유동성 행사가 IV 0 보정
    valid_ivs = pd.concat([
        calls.loc[calls["impliedVolatility"] > 0.05, "impliedVolatility"],
        puts.loc[puts["impliedVolatility"] > 0.05, "impliedVolatility"],
    ])
    fallback_iv = float(valid_ivs.median()) if len(valid_ivs) > 0 else 0.35
    holiday_fallback = len(valid_ivs) == 0

    calls = calls.copy()
    puts = puts.copy()
    calls["iv_clean"] = np.where(calls["impliedVolatility"] > 0.05, calls["impliedVolatility"], fallback_iv)
    puts["iv_clean"] = np.where(puts["impliedVolatility"] > 0.05, puts["impliedVolatility"], fallback_iv)

    # 현재가 주변 행사가 병합
    c_sub = calls[["strike", "openInterest", "volume", "iv_clean"]].rename(
        columns={"openInterest": "c_oi", "volume": "c_vol", "iv_clean": "c_iv"}
    )
    p_sub = puts[["strike", "openInterest", "volume", "iv_clean"]].rename(
        columns={"openInterest": "p_oi", "volume": "p_vol", "iv_clean": "p_iv"}
    )
    df = pd.merge(c_sub, p_sub, on="strike", how="outer").fillna(0.0).sort_values("strike")
    df["c_iv"] = np.where(df["c_iv"] > 0.05, df["c_iv"], fallback_iv)
    df["p_iv"] = np.where(df["p_iv"] > 0.05, df["p_iv"], fallback_iv)

    # 현재가 기준 딜러 GEX ($M per 1% move)
    c_gam = bs_gamma(spot, df["strike"].values, T, r, df["c_iv"].values)
    p_gam = bs_gamma(spot, df["strike"].values, T, r, df["p_iv"].values)
    df["c_gex"] = c_gam * df["c_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
    df["p_gex"] = -p_gam * df["p_oi"].values * 100.0 * spot * spot * 0.01 / 1e6
    df["net_gex"] = df["c_gex"] + df["p_gex"]

    near = df[(df["strike"] >= spot * 0.72) & (df["strike"] <= spot * 1.28)].copy()
    if near.empty:
        near = df.copy()

    # Call Wall / Put Wall
    up_zone = near[near["strike"] >= spot * 0.95]
    dn_zone = near[near["strike"] <= spot * 1.05]
    call_wall = float(up_zone.loc[up_zone["c_gex"].idxmax(), "strike"]) if not up_zone.empty and up_zone["c_gex"].max() > 0 else float(near.loc[near["c_oi"].idxmax(), "strike"])
    put_wall = float(dn_zone.loc[dn_zone["p_gex"].idxmin(), "strike"]) if not dn_zone.empty and dn_zone["p_gex"].min() < 0 else float(near.loc[near["p_oi"].idxmax(), "strike"])

    # Zero Gamma (감마 플립) 추정
    grid = np.linspace(spot * 0.75, spot * 1.25, 65)
    k_arr = near["strike"].values
    coi_arr = near["c_oi"].values
    poi_arr = near["p_oi"].values
    civ_arr = near["c_iv"].values
    piv_arr = near["p_iv"].values

    gex_curve = []
    for s in grid:
        cg = bs_gamma(s, k_arr, T, r, civ_arr) * coi_arr
        pg = bs_gamma(s, k_arr, T, r, piv_arr) * poi_arr
        gex_curve.append(float(np.sum(cg - pg)))

    zero_gamma = None
    best_dist = 1e9
    for i in range(len(grid) - 1):
        if gex_curve[i] == 0:
            cand = float(grid[i])
        elif gex_curve[i] * gex_curve[i + 1] < 0:
            w = abs(gex_curve[i]) / (abs(gex_curve[i]) + abs(gex_curve[i + 1]))
            cand = float(grid[i] + w * (grid[i + 1] - grid[i]))
        else:
            continue
        if abs(cand - spot) < best_dist:
            best_dist = abs(cand - spot)
            zero_gamma = cand

    # ATM IV & 1σ 예상 변동폭
    atm_row = near.iloc[(near["strike"] - spot).abs().argsort()[:2]]
    atm_iv = float(np.mean([atm_row["c_iv"].mean(), atm_row["p_iv"].mean()]))
    em_dollar = spot * atm_iv * math.sqrt(T)
    em_pct = (em_dollar / spot) * 100.0

    # Max Pain
    mp_candidates = near["strike"].values
    payouts = []
    for k_test in mp_candidates:
        c_pay = np.sum(np.maximum(k_test - k_arr, 0.0) * coi_arr)
        p_pay = np.sum(np.maximum(k_arr - k_test, 0.0) * poi_arr)
        payouts.append(c_pay + p_pay)
    max_pain = float(mp_candidates[int(np.argmin(payouts))]) if len(payouts) > 0 else spot

    tot_c_vol, tot_p_vol = float(df["c_vol"].sum()), float(df["p_vol"].sum())
    tot_c_oi, tot_p_oi = float(df["c_oi"].sum()), float(df["p_oi"].sum())
    vol_pc = (tot_p_vol / tot_c_vol) if tot_c_vol > 0 else 0.0
    oi_pc = (tot_p_oi / tot_c_oi) if tot_c_oi > 0 else 0.0

    return {
        "dte": dte,
        "atm_iv": atm_iv * 100.0,
        "em_dollar": em_dollar,
        "em_pct": em_pct,
        "em_low": spot - em_dollar,
        "em_high": spot + em_dollar,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "zero_gamma": zero_gamma,
        "net_gex": float(df["net_gex"].sum()),
        "max_pain": max_pain,
        "vol_pc": vol_pc,
        "oi_pc": oi_pc,
        "tot_oi": int(tot_c_oi + tot_p_oi),
        "tot_vol": int(tot_c_vol + tot_p_vol),
        "near_df": near,
        "holiday_fallback": holiday_fallback,
    }


# ---------------- UI ----------------
st.title("📡 옵션 감마 채널 레이더")
st.caption("Yahoo Finance 무료 지연 데이터 기반 · 전 미국 종목 티커 검색 지원")

if "selected_ticker" not in st.session_state:
    st.session_state.selected_ticker = "QQQ"

# 빠른 선택 버튼 (핵심 9종목)
cols = st.columns(5)
for idx, t in enumerate(CORE_TICKERS):
    if cols[idx % 5].button(t, use_container_width=True, type="primary" if st.session_state.selected_ticker == t else "secondary"):
        st.session_state.selected_ticker = t

# 자유 티커 검색창
search_col, btn_col = st.columns([3, 1])
custom_input = search_col.text_input(
    "티커 직접 검색 (예: TSLA, AVGO, SPY, ORCL, AAPL)",
    value=st.session_state.selected_ticker,
    label_visibility="collapsed",
    placeholder="티커 입력 (예: TSLA, AVGO, SPY)",
).strip().upper()

if btn_col.button("🔍 조회", use_container_width=True):
    if custom_input:
        st.session_state.selected_ticker = custom_input
        st.cache_data.clear()

ticker = custom_input if custom_input else st.session_state.selected_ticker

with st.spinner(f"{ticker} 주가 및 옵션 체인 불러오는 중..."):
    meta = get_ticker_meta(ticker)

if not meta:
    st.error(f"'{ticker}' 주가 데이터를 찾을 수 없습니다. 미국 상장 티커(예: NVDA, TSLA, SPY)인지 확인해 주세요.")
    st.stop()

spot = meta["spot"]
chg_pct = meta["chg_pct"]
expirations = meta["expirations"]

# 상단 가격 배너
c1, c2 = st.columns(2)
c1.metric(f"{ticker} 현재가", f"${spot:,.2f}", f"{chg_pct:+.2f}%")

if not expirations:
    st.warning(f"{ticker}은(는) 야후 파이낸스에서 조회 가능한 옵션 체인이 없습니다.")
    st.stop()

# 기본 만기: 10일 이상 남은 가장 가까운 만기(월물 우선) 선택
now_d = datetime.now(timezone.utc).date()
default_idx = 0
for i, e in enumerate(expirations):
    if (datetime.strptime(e, "%Y-%m-%d").date() - now_d).days >= 12:
        default_idx = i
        break

expiry = c2.selectbox("옵션 만기일 선택", expirations, index=default_idx)

with st.spinner(f"{ticker} ({expiry}) 감마·채널 계산 중..."):
    calls, puts = fetch_option_chain(ticker, expiry)
    res = analyze_chain(spot, expiry, calls, puts)

if res["holiday_fallback"]:
    st.info("휴장일 또는 장외 시간이라 일부 IV 값이 비어 있어 기본 변동성(35%)으로 보정 계산했습니다.")

# 핵심 옵션 지표 카드
m1, m2, m3 = st.columns(3)
cw_gap = (res["call_wall"] - spot) / spot * 100.0
pw_gap = (res["put_wall"] - spot) / spot * 100.0
m1.metric("Call Wall (상단 저항)", f"${res['call_wall']:,.1f}", f"{cw_gap:+.1f}%")

if res["zero_gamma"] is not None:
    zg_gap = (res["zero_gamma"] - spot) / spot * 100.0
    m2.metric("Zero Gamma (감마 플립)", f"${res['zero_gamma']:,.1f}", f"{zg_gap:+.1f}%")
else:
    regime_txt = "양의 감마 우세" if res["net_gex"] >= 0 else "음의 감마 우세"
    m2.metric("Zero Gamma", regime_txt, f"Net GEX {res['net_gex']:+.1f}M")

m3.metric("Put Wall (하단 지지)", f"${res['put_wall']:,.1f}", f"{pw_gap:+.1f}%")

m4, m5, m6 = st.columns(3)
m4.metric(f"1σ 예상 범위 (D-{res['dte']})", f"±{res['em_pct']:.1f}%", f"${res['em_low']:,.1f} – ${res['em_high']:,.1f}")
m5.metric("Max Pain / ATM IV", f"${res['max_pain']:,.1f}", f"IV {res['atm_iv']:.1f}%")
m6.metric("P/C 비율 (OI / 거래량)", f"{res['oi_pc']:.2f} / {res['vol_pc']:.2f}", f"OI {res['tot_oi']:,}")

# 감마 레짐 상태 배너
if res["zero_gamma"] is not None and spot < res["zero_gamma"]:
    st.error(f"🔴 **네거티브 감마 구간** (현재가 ${spot:.2f} < 감마 플립 ${res['zero_gamma']:.2f}) — 변동성 확대 주의")
elif spot >= res["call_wall"] * 0.99:
    st.warning(f"🟠 **상단 콜월 밀착·돌파 구간** (Call Wall ${res['call_wall']:.1f}) — 추격 주의 · 분할 익절 검토")
else:
    st.success(f"🟢 **양의 감마 박스권** (${res['put_wall']:.1f} – ${res['call_wall']:.1f}) — 딜러 헤지 안정 구간")

# 보유 종목 목표 매도가 오버레이 안내
if ticker in TARGET_PLANS:
    plan = TARGET_PLANS[ticker]
    t1_txt = f"1차 ${plan['t1']} ({plan['q1']}주)" if plan["t1"] else "1차 없음"
    t2_txt = f"2차 ${plan['t2']} ({plan['q2']}주)" if plan["t2"] else "2차 없음"
    st.info(f"🎯 **내 목표 매도가 ({ticker}):** {t1_txt} · {t2_txt} | 메모: {plan['note']}")

# 1) 수평 옵션 채널 맵
fig_map = go.Figure()
fig_map.add_shape(
    type="rect", x0=res["em_low"], x1=res["em_high"], y0=-0.25, y1=0.25,
    fillcolor="rgba(59, 130, 246, 0.22)", line_width=0,
)
markers = [
    ("Put Wall", res["put_wall"], "#22c55e", "diamond"),
    ("Max Pain", res["max_pain"], "#a855f7", "circle-open"),
    ("현재가", spot, "#f8fafc", "circle"),
    ("Call Wall", res["call_wall"], "#ef4444", "diamond"),
]
if res["zero_gamma"] is not None:
    markers.append(("Zero Gamma", res["zero_gamma"], "#f59e0b", "x"))
if ticker in TARGET_PLANS:
    if TARGET_PLANS[ticker]["t1"]:
        markers.append(("1차 매도", TARGET_PLANS[ticker]["t1"], "#38bdf8", "star"))
    if TARGET_PLANS[ticker]["t2"]:
        markers.append(("2차 매도", TARGET_PLANS[ticker]["t2"], "#06b6d4", "star"))

for label, val, color, sym in markers:
    fig_map.add_trace(go.Scatter(
        x=[val], y=[0], mode="markers+text", name=label,
        marker=dict(size=14, color=color, symbol=sym, line=dict(width=1.5, color="#0f172a")),
        text=[f"{label}<br>${val:,.1f}"], textposition="top center",
        hovertemplate=f"{label}: ${val:,.2f}<extra></extra>",
    ))

fig_map.update_layout(
    title="가격 채널 맵 (파란 음영 = 1σ 예상 변동폭)",
    height=210, margin=dict(l=15, r=15, t=45, b=20),
    yaxis=dict(visible=False, range=[-0.6, 0.9]),
    xaxis=dict(title="가격 ($)"),
    showlegend=False, template="plotly_dark",
)
st.plotly_chart(fig_map, use_container_width=True)

# 2) 행사가별 콜/풋 미결제(OI) 분포 차트
view_df = res["near_df"]
view_df = view_df[(view_df["strike"] >= spot * 0.80) & (view_df["strike"] <= spot * 1.20)]

fig_oi = go.Figure()
fig_oi.add_trace(go.Bar(x=view_df["strike"], y=view_df["c_oi"], name="콜 OI (저항)", marker_color="#ef4444"))
fig_oi.add_trace(go.Bar(x=view_df["strike"], y=-view_df["p_oi"], name="풋 OI (지지)", marker_color="#22c55e"))
fig_oi.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", annotation_text=f"현재가 ${spot:.1f}")
if res["zero_gamma"] is not None:
    fig_oi.add_vline(x=res["zero_gamma"], line_dash="dot", line_color="#f59e0b", annotation_text="ZG")

fig_oi.update_layout(
    title=f"{ticker} ({expiry}) 행사가별 콜/풋 미결제(OI) 벽",
    barmode="relative", height=360,
    margin=dict(l=15, r=15, t=45, b=20),
    xaxis_title="행사가 ($)", yaxis_title="미결제 약정 (위: 콜 / 아래: 풋)",
    legend=dict(orientation="h", y=1.08),
    template="plotly_dark",
)
st.plotly_chart(fig_oi, use_container_width=True)

with st.expander("📋 주요 행사가 상세 표 보기"):
    tbl = view_df[["strike", "c_oi", "p_oi", "c_vol", "p_vol", "net_gex"]].copy()
    tbl.columns = ["행사가($)", "콜 OI", "풋 OI", "콜 거래량", "풋 거래량", "Net GEX($M)"]
    st.dataframe(tbl.style.format({"행사가($)": "{:.1f}", "콜 OI": "{:,.0f}", "풋 OI": "{:,.0f}", "Net GEX($M)": "{:+.2f}"}), use_container_width=True)
