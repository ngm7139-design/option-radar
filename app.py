from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import math
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

st.set_page_config(
    page_title="옵션 감마 채널 레이더 v3",
    page_icon="📡",
    layout="centered",
)

CORE_TICKERS = ["QQQ", "GOOGL", "ANT", "SPCX", "PLTR", "ANET", "NVDA", "AMZN", "META"]
TARGET_PLANS = {
    "GOOGL": {"t1": 293.0, "q1": 150, "t2": 300.0, "q2": 150, "note": "단일 비중 축소 1순위"},
    "ANT": {"t1": 158.0, "q1": 100, "t2": 164.0, "q2": 80, "note": "1/5 락업 전 원금 100% 회수"},
    "SPCX": {"t1": 156.0, "q1": 50, "t2": 160.0, "q2": 50, "note": "$160 콜월 절반 축소"},
    "PLTR": {"t1": 210.0, "q1": 50, "t2": 220.0, "q2": 50, "note": "2월 실적 IV 절벽 유의"},
    "ANET": {"t1": 237.5, "q1": 40, "t2": 250.0, "q2": 30, "note": "초박형 유동성 ($220 지지선)"},
    "AMZN": {"t1": 276.0, "q1": 50, "t2": 285.0, "q2": 50, "note": "$275 콜월 소량 트림"},
    "META": {"t1": 748.0, "q1": 20, "t2": None, "q2": 0, "note": "감마 쿠션 최상, 코어 유지"},
    "NVDA": {"t1": None, "q1": 0, "t2": 152.5, "q2": 50, "note": "코어 유지 ($134 이탈 감시)"},
}

MACRO_SPECS = [
    {"key": "VIX", "label": "VIX (변동성)", "tickers": ["^VIX"], "warn": 20.0, "danger": 25.0, "fmt": "{:.2f}", "scale_10y": False},
    {"key": "US10Y", "label": "미 10년물", "tickers": ["^TNX"], "warn": 4.80, "danger": 5.00, "fmt": "{:.2f}%", "scale_10y": True},
    {"key": "DXY", "label": "달러 (DXY)", "tickers": ["DX-Y.NYB", "DX=F"], "warn": 104.0, "danger": 106.0, "fmt": "{:.2f}", "scale_10y": False},
    {"key": "BRENT", "label": "브렌트유", "tickers": ["BZ=F", "CL=F"], "warn": 85.0, "danger": 90.0, "fmt": "${:.2f}", "scale_10y": False},
]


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

    chosen = []
    chosen_set = set()
    for tgt in targets:
        best = None
        best_diff = 1e9
        for e, d in pool:
            if e in chosen_set:
                continue
            diff = abs(d - tgt)
            if diff < best_diff:
                best_diff = diff
                best = e
        if best is not None:
            chosen.append(best)
            chosen_set.add(best)

    chosen.sort()
    return chosen if chosen else [pool[0][0]]


def _fetch_one_macro(spec: dict) -> dict:
    for sym in spec["tickers"]:
        try:
            tk = yf.Ticker(sym)
            hist = tk.history(period="5d")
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
            chg = val - prev
            chg_pct = (chg / prev * 100.0) if prev else 0.0
            if val >= spec["danger"]:
                status, level = "🔴 경보", 2
            elif val >= spec["warn"]:
                status, level = "🟠 경계", 1
            else:
                status, level = "🟢 안정", 0
            return {
                "key": spec["key"],
                "label": spec["label"],
                "symbol": sym,
                "ok": True,
                "val": val,
                "val_str": spec["fmt"].format(val),
                "chg": chg,
                "chg_pct": chg_pct,
                "warn": spec["warn"],
                "danger": spec["danger"],
                "status": status,
                "level": level,
            }
        except Exception:
            continue
    return {"key": spec["key"], "label": spec["label"], "ok": False, "status": "⚪ 조회실패", "level": 0}


@st.cache_data(ttl=300, show_spinner=False)
def fetch_macro_alerts() -> list[dict]:
    with ThreadPoolExecutor(max_workers=4) as ex:
        return list(ex.map(_fetch_one_macro, MACRO_SPECS))


def compute_hv20(closes: pd.Series) -> tuple[float | None, int]:
    closes = closes.dropna()
    if len(closes) < 6:
        return None, 0
    log_ret = np.log(closes / closes.shift(1)).dropna()
    window = log_ret.tail(20)
    if len(window) < 5:
        return None, 0
    hv = float(window.std(ddof=1) * math.sqrt(252.0) * 100.0)
    return hv, len(window)


def classify_iv_hv(atm_iv: float, hv20: float | None):
    if hv20 is None or hv20 <= 0:
        return "⚪ HV 미산출", None, "상장 기간이 짧거나 거래일이 부족해 HV20을 계산할 수 없습니다."
    vrp = atm_iv - hv20
    if vrp <= -5.0:
        return (
            "💎 저평가 (헤지 적기)",
            vrp,
            f"옵션 IV({atm_iv:.1f}%)가 20일 실현변동성({hv20:.1f}%)보다 {abs(vrp):.1f}%p 저렴합니다. 보호 풋·칼라 헤지 가성비가 높은 구간입니다.",
        )
    if vrp >= 5.0:
        return (
            "🔥 고평가 (프리미엄 과열)",
            vrp,
            f"옵션 IV({atm_iv:.1f}%)가 20일 실현변동성({hv20:.1f}%)보다 +{vrp:.1f}%p 비쌉니다. 이벤트·실적·락업 경계심이 가격에 두껍게 반영돼 있습니다.",
        )
    return (
        "⚖️ 적정 (균형)",
        vrp,
        f"옵션 IV({atm_iv:.1f}%)와 20일 실현변동성({hv20:.1f}%)의 차이({vrp:+.1f}%p)가 정상 균형 범위입니다.",
    )


def compute_skew_5pct(spot: float, calls: pd.DataFrame, puts: pd.DataFrame):
    c_valid = calls[calls["impliedVolatility"] > 0.05]
    p_valid = puts[puts["impliedVolatility"] > 0.05]
    if c_valid.empty or p_valid.empty:
        return None, None, None

    p_tgt = spot * 0.95
    c_tgt = spot * 1.05
    p_row = p_valid.iloc[(p_valid["strike"] - p_tgt).abs().argsort()[:1]].iloc[0]
    c_row = c_valid.iloc[(c_valid["strike"] - c_tgt).abs().argsort()[:1]].iloc[0]

    if abs(p_row["strike"] - p_tgt) / spot > 0.12 or abs(c_row["strike"] - c_tgt) / spot > 0.12:
        return None, None, None

    p_iv = float(p_row["impliedVolatility"]) * 100.0
    c_iv = float(c_row["impliedVolatility"]) * 100.0
    return p_iv - c_iv, p_iv, c_iv


@st.cache_data(ttl=300, show_spinner=False)
def get_ticker_meta(symbol: str):
    try:
        tk = yf.Ticker(symbol)
        hist = tk.history(period="3mo")
        spot = None
        prev_close = None
        try:
            fi = tk.fast_info
            spot = fi.get("lastPrice") or fi.get("last_price")
            prev_close = fi.get("previousClose") or fi.get("previous_close")
        except Exception:
            pass

        hv20, hv_days = (None, 0)
        if hist is not None and not hist.empty:
            closes = hist["Close"].dropna()
            if not closes.empty:
                hv20, hv_days = compute_hv20(closes)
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
            "hv_days": hv_days,
            "expirations": expirations,
        }
    except Exception:
        return None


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

    c_sub = c_sub.groupby("strike", as_index=False).agg(
        c_oi=("openInterest", "sum"),
        c_vol=("volume", "sum"),
        c_iv=("c_iv", "mean"),
    )
    p_sub = p_sub.groupby("strike", as_index=False).agg(
        p_oi=("openInterest", "sum"),
        p_vol=("volume", "sum"),
        p_iv=("p_iv", "mean"),
    )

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
    grid = np.linspace(spot * 0.75, spot * 1.25, 61)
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
        cg = bs_gamma(s_col, k_row, T, r, civ) * coi
        pg = bs_gamma(s_col, k_row, T, r, piv) * poi
        total_curve += np.sum(cg - pg, axis=1)

    zero_gamma = None
    best_dist = 1e9
    for i in range(len(grid) - 1):
        v1, v2 = total_curve[i], total_curve[i + 1]
        if v1 == 0:
            cand = float(grid[i])
        elif v1 * v2 < 0:
            w = abs(v1) / (abs(v1) + abs(v2))
            cand = float(grid[i] + w * (grid[i + 1] - grid[i]))
        else:
            continue
        if abs(cand - spot) < best_dist:
            best_dist = abs(cand - spot)
            zero_gamma = cand
    return zero_gamma


def extract_walls(spot: float, agg_df: pd.DataFrame):
    near = agg_df[(agg_df["strike"] >= spot * 0.72) & (agg_df["strike"] <= spot * 1.28)].copy()
    if near.empty:
        near = agg_df.copy()

    up_zone = near[near["strike"] >= spot * 0.96]
    dn_zone = near[near["strike"] <= spot * 1.04]

    if not up_zone.empty and up_zone["c_gex"].max() > 0:
        call_wall = float(up_zone.loc[up_zone["c_gex"].idxmax(), "strike"])
    else:
        call_wall = float(near.loc[near["c_oi"].idxmax(), "strike"]) if near["c_oi"].max() > 0 else spot

    if not dn_zone.empty and dn_zone["p_gex"].min() < 0:
        put_wall = float(dn_zone.loc[dn_zone["p_gex"].idxmin(), "strike"])
    else:
        put_wall = float(near.loc[near["p_oi"].idxmax(), "strike"]) if near["p_oi"].max() > 0 else spot

    return call_wall, put_wall, near


def analyze_single_expiry(spot: float, expiry: str, calls: pd.DataFrame, puts: pd.DataFrame):
    df, dte, T, holiday_fallback = prepare_expiry_df(spot, expiry, calls, puts)
    call_wall, put_wall, near = extract_walls(spot, df)
    zero_gamma = find_zero_gamma(spot, [(T, near)])

    atm_rows = near.iloc[(near["strike"] - spot).abs().argsort()[:2]]
    atm_iv = float(np.mean([atm_rows["c_iv"].mean(), atm_rows["p_iv"].mean()]))
    em_dollar = spot * atm_iv * math.sqrt(T)
    em_pct = (em_dollar / spot) * 100.0
    skew_pt, skew_piv, skew_civ = compute_skew_5pct(spot, calls, puts)

    k_arr = near["strike"].values
    coi_arr = near["c_oi"].values
    poi_arr = near["p_oi"].values
    payouts = [
        float(np.sum(np.maximum(kt - k_arr, 0.0) * coi_arr) + np.sum(np.maximum(k_arr - kt, 0.0) * poi_arr))
        for kt in k_arr
    ]
    max_pain = float(k_arr[int(np.argmin(payouts))]) if len(payouts) > 0 else spot

    tot_c_vol, tot_p_vol = float(df["c_vol"].sum()), float(df["p_vol"].sum())
    tot_c_oi, tot_p_oi = float(df["c_oi"].sum()), float(df["p_oi"].sum())

    return {
        "mode": f"단독 만기 ({expiry})",
        "used_expiries": [expiry],
        "dte": dte,
        "atm_iv": atm_iv * 100.0,
        "skew_pt": skew_pt,
        "skew_piv": skew_piv,
        "skew_civ": skew_civ,
        "em_dollar": em_dollar,
        "em_pct": em_pct,
        "em_low": spot - em_dollar,
        "em_high": spot + em_dollar,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "zero_gamma": zero_gamma,
        "net_gex": float(df["net_gex"].sum()),
        "max_pain": max_pain,
        "vol_pc": (tot_p_vol / tot_c_vol) if tot_c_vol > 0 else 0.0,
        "oi_pc": (tot_p_oi / tot_c_oi) if tot_c_oi > 0 else 0.0,
        "tot_oi": int(tot_c_oi + tot_p_oi),
        "tot_vol": int(tot_c_vol + tot_p_vol),
        "near_df": near,
        "holiday_fallback": holiday_fallback,
    }


@st.cache_data(ttl=300, show_spinner=False)
def analyze_multi_expiry(symbol: str, spot: float, expirations: tuple, ref_expiry: str, targets: tuple, max_dte: int = 45):
    selected = select_expirations_by_targets(list(expirations), list(targets), max_dte=max_dte)
    if ref_expiry not in selected:
        selected = sorted(list(set(selected + [ref_expiry])))

    frames = []
    expiry_slices = []
    used = []
    any_holiday = False
    ref_result = None

    for exp in selected:
        try:
            calls, puts = fetch_option_chain(symbol, exp)
            df, dte, T, hf = prepare_expiry_df(spot, exp, calls, puts)
            near_slice = df[(df["strike"] >= spot * 0.72) & (df["strike"] <= spot * 1.28)]
            if near_slice.empty:
                near_slice = df
            frames.append(df[["strike", "c_oi", "p_oi", "c_vol", "p_vol", "c_gex", "p_gex", "net_gex"]])
            expiry_slices.append((T, near_slice))
            used.append(exp)
            any_holiday = any_holiday or hf
            if exp == ref_expiry:
                ref_result = analyze_single_expiry(spot, exp, calls, puts)
        except Exception:
            continue

    if not frames:
        return None

    agg = pd.concat(frames, ignore_index=True).groupby("strike", as_index=False).sum().sort_values("strike")
    call_wall, put_wall, near = extract_walls(spot, agg)
    zero_gamma = find_zero_gamma(spot, expiry_slices)

    tot_c_vol, tot_p_vol = float(agg["c_vol"].sum()), float(agg["p_vol"].sum())
    tot_c_oi, tot_p_oi = float(agg["c_oi"].sum()), float(agg["p_oi"].sum())

    if ref_result is None:
        calls, puts = fetch_option_chain(symbol, used[0])
        ref_result = analyze_single_expiry(spot, used[0], calls, puts)

    return {
        "mode": f"전 만기 통합 (0–{max_dte}일 · {len(used)}개 만기)",
        "used_expiries": used,
        "ref_expiry": ref_expiry,
        "dte": ref_result["dte"],
        "atm_iv": ref_result["atm_iv"],
        "skew_pt": ref_result["skew_pt"],
        "skew_piv": ref_result["skew_piv"],
        "skew_civ": ref_result["skew_civ"],
        "em_dollar": ref_result["em_dollar"],
        "em_pct": ref_result["em_pct"],
        "em_low": ref_result["em_low"],
        "em_high": ref_result["em_high"],
        "call_wall": call_wall,
        "put_wall": put_wall,
        "zero_gamma": zero_gamma,
        "net_gex": float(agg["net_gex"].sum()),
        "max_pain": ref_result["max_pain"],
        "vol_pc": (tot_p_vol / tot_c_vol) if tot_c_vol > 0 else 0.0,
        "oi_pc": (tot_p_oi / tot_c_oi) if tot_c_oi > 0 else 0.0,
        "tot_oi": int(tot_c_oi + tot_p_oi),
        "tot_vol": int(tot_c_vol + tot_p_vol),
        "near_df": near,
        "holiday_fallback": any_holiday,
    }


@st.cache_data(ttl=300, show_spinner=False)
def analyze_term_structure(symbol: str, spot: float, expirations: tuple):
    term_exps = select_expirations_by_targets(list(expirations), [2, 8, 16, 28, 45, 70], max_dte=110)
    rows = []
    for exp in term_exps:
        try:
            calls, puts = fetch_option_chain(symbol, exp)
            res = analyze_single_expiry(spot, exp, calls, puts)
            rows.append({
                "만기일": exp,
                "DTE": res["dte"],
                "ATM IV(%)": round(res["atm_iv"], 1),
                "1σ 변동(%)": round(res["em_pct"], 1),
                "거래량 P/C": round(res["vol_pc"], 2),
                "미결제 P/C": round(res["oi_pc"], 2),
                "총 OI": res["tot_oi"],
                "총 거래량": res["tot_vol"],
                "Max Pain": round(res["max_pain"], 1),
            })
        except Exception:
            continue
    return pd.DataFrame(rows)


def pick_default_expiry(expirations: list) -> str:
    now_d = datetime.now(timezone.utc).date()
    for e in expirations:
        if (datetime.strptime(e, "%Y-%m-%d").date() - now_d).days >= 12:
            return e
    return expirations[0]


def classify_regime(spot: float, call_wall: float, zero_gamma: float | None, net_gex: float):
    if zero_gamma is not None and spot < zero_gamma:
        return "🔴 네거티브 감마"
    if zero_gamma is None and net_gex < 0:
        return "🔴 네거티브 감마"
    if spot >= call_wall * 0.99:
        return "🟠 콜월 밀착"
    return "🟢 양의 감마"


def _scan_one_ticker(symbol: str):
    meta = get_ticker_meta(symbol)
    if not meta or not meta["expirations"]:
        return {"symbol": symbol, "ok": False}

    spot = meta["spot"]
    hv20 = meta["hv20"]
    ref_exp = pick_default_expiry(meta["expirations"])
    multi = analyze_multi_expiry(
        symbol,
        spot,
        tuple(meta["expirations"]),
        ref_exp,
        targets=(3, 15, 30, 45),
        max_dte=45,
    )
    if not multi:
        return {"symbol": symbol, "ok": False}

    zg = multi["zero_gamma"]
    zg_gap = ((zg - spot) / spot * 100.0) if zg is not None else None
    cw_gap = (multi["call_wall"] - spot) / spot * 100.0
    regime = classify_regime(spot, multi["call_wall"], zg, multi["net_gex"])
    iv_badge, vrp, _ = classify_iv_hv(multi["atm_iv"], hv20)

    plan = TARGET_PLANS.get(symbol, {})
    t1 = plan.get("t1")
    t1_gap = ((t1 - spot) / spot * 100.0) if t1 else None

    return {
        "symbol": symbol,
        "ok": True,
        "spot": spot,
        "chg_pct": meta["chg_pct"],
        "hv20": hv20,
        "regime": regime,
        "call_wall": multi["call_wall"],
        "cw_gap": cw_gap,
        "zero_gamma": zg,
        "zg_gap": zg_gap,
        "put_wall": multi["put_wall"],
        "net_gex": multi["net_gex"],
        "oi_pc": multi["oi_pc"],
        "atm_iv": multi["atm_iv"],
        "iv_badge": iv_badge,
        "vrp": vrp,
        "ref_expiry": ref_exp,
        "t1": t1,
        "t1_gap": t1_gap,
    }


@st.cache_data(ttl=600, show_spinner=False)
def scan_core_tickers():
    with ThreadPoolExecutor(max_workers=3) as ex:
        return list(ex.map(_scan_one_ticker, CORE_TICKERS))


# ==================== 메인 앱 UI ====================
head_l, head_r = st.columns([4, 1])
head_l.title("📡 옵션 감마 채널 레이더 v3")
if head_r.button("🔄 갱신", use_container_width=True):
    st.cache_data.clear()
    st.rerun()
st.caption("거시 4대 경보선 + QQQ 마스터 신호등 + 전 만기 통합 GEX(0–45일) + IV/HV20 평가")

# 1. [신규 4번] 거시 4대 경보선 상단 미니 바
macro_data = fetch_macro_alerts()
danger_cnt = sum(1 for m in macro_data if m.get("ok") and m["level"] == 2)
warn_cnt = sum(1 for m in macro_data if m.get("ok") and m["level"] == 1)

m_cols = st.columns(4)
for idx, m in enumerate(macro_data):
    if m.get("ok"):
        m_cols[idx].metric(
            f"{m['status'][:2]} {m['label']}",
            m["val_str"],
            f"{m['chg_pct']:+.2f}%",
            delta_color="inverse",
        )
    else:
        m_cols[idx].metric(m["label"], "—", "조회실패")

st.caption(
    f"거시 경보 기준: VIX ≥20/25 · 10년물 ≥4.8%/5.0% · DXY ≥104/106 · 브렌트 ≥$85/$90  "
    f"(현재 🔴 경보 {danger_cnt} · 🟠 경계 {warn_cnt})"
)

# 2. QQQ 마스터 신호등 + 9종목 통합 스캔
with st.spinner("QQQ 마스터 신호등 및 9종목 통합 감마·변동성 스캔 중..."):
    scan_results = scan_core_tickers()

qqq_row = next((r for r in scan_results if r["symbol"] == "QQQ" and r.get("ok")), None)
if qqq_row:
    q_spot = qqq_row["spot"]
    q_cw = qqq_row["call_wall"]
    q_zg = qqq_row["zero_gamma"]
    q_pw = qqq_row["put_wall"]
    q_zg_str = f"${q_zg:,.1f} ({qqq_row['zg_gap']:+.1f}%)" if q_zg is not None else "미산출"
    q_vrp_str = f" · 옵션 {qqq_row['iv_badge']} (IV {qqq_row['atm_iv']:.1f}% / HV {qqq_row['hv20']:.1f}%)" if qqq_row.get("hv20") else ""

    if qqq_row["regime"].startswith("🔴"):
        st.error(f"🚨 **QQQ 마스터: 네거티브 감마 경고** | **${q_spot:,.2f}** ({qqq_row['chg_pct']:+.2f}%) · ZG **{q_zg_str}** 하향 이탈{q_vrp_str}")
    elif qqq_row["regime"].startswith("🟠"):
        st.warning(f"🟠 **QQQ 마스터: 상단 콜월 밀착** | **${q_spot:,.2f}** ({qqq_row['chg_pct']:+.2f}%) · CW **${q_cw:,.1f}** · ZG **{q_zg_str}**{q_vrp_str}")
    else:
        st.success(f"🟢 **QQQ 마스터: 양의 감마 박스권** | **${q_spot:,.2f}** ({qqq_row['chg_pct']:+.2f}%) · 채널 **${q_pw:,.1f} – ${q_cw:,.1f}** · ZG **{q_zg_str}**{q_vrp_str}")

tab1, tab2 = st.tabs(["📊 9종목 통합 스캐너", "🔍 종목 정밀 분석 (자유 검색)"])

# ==================== TAB 1: 9종목 통합 스캐너 ====================
with tab1:
    valid_rows = [r for r in scan_results if r.get("ok")]
    neg_cnt = sum(1 for r in valid_rows if r["regime"].startswith("🔴"))
    cw_cnt = sum(1 for r in valid_rows if r["regime"].startswith("🟠"))
    cheap_cnt = sum(1 for r in valid_rows if r["iv_badge"].startswith("💎"))
    t1_near = sum(1 for r in valid_rows if r["t1_gap"] is not None and r["t1_gap"] <= 2.5)

    k1, k2, k3 = st.columns(3)
    k1.metric("경고 / 콜월 밀착", f"🔴 {neg_cnt} / 🟠 {cw_cnt}", f"총 {len(valid_rows)}종목 스캔")
    k2.metric("옵션 저평가 (헤지 적기)", f"💎 {cheap_cnt}종목", "IV ≤ HV20 - 5%p")
    k3.metric("1차 목표가 근접", f"🎯 {t1_near}종목", "현재가 +2.5% 이내")

    table_data = []
    for r in valid_rows:
        zg_txt = f"${r['zero_gamma']:,.1f} ({r['zg_gap']:+.1f}%)" if r["zero_gamma"] is not None else "—"
        hv_txt = f"{r['atm_iv']:.1f}% / {r['hv20']:.1f}%" if r.get("hv20") else f"{r['atm_iv']:.1f}% / —"
        vrp_short = r["iv_badge"].split(" ")[0] + (f" {r['vrp']:+.1f}p" if r["vrp"] is not None else "")
        if r["t1"] is not None:
            t1_txt = f"${r['t1']:,.1f} ({r['t1_gap']:+.1f}%)"
            if r["t1_gap"] <= 0:
                t1_txt = f"🎯 {t1_txt}"
        else:
            t1_txt = "코어 유지"

        table_data.append({
            "종목": r["symbol"],
            "감마 레짐": r["regime"],
            "현재가($)": round(r["spot"], 2),
            "등락(%)": f"{r['chg_pct']:+.2f}%",
            "Call Wall": f"${r['call_wall']:,.1f} ({r['cw_gap']:+.1f}%)",
            "Zero Gamma": zg_txt,
            "Put Wall": f"${r['put_wall']:,.1f}",
            "IV / HV20": hv_txt,
            "옵션 평가": vrp_short,
            "OI P/C": round(r["oi_pc"], 2),
            "1차 목표가": t1_txt,
        })

    if table_data:
        st.dataframe(pd.DataFrame(table_data), use_container_width=True, hide_index=True)

        # 하방 감마 쿠션 비교 차트
        zg_rows = [r for r in valid_rows if r["zg_gap"] is not None]
        if zg_rows:
            zg_df = pd.DataFrame(zg_rows).sort_values("zg_gap", ascending=False)
            colors = [
                "#ef4444" if g > 0 else ("#f59e0b" if g > -6.0 else "#22c55e")
                for g in zg_df["zg_gap"]
            ]
            fig_buf = go.Figure(go.Bar(
                x=zg_df["symbol"],
                y=zg_df["zg_gap"],
                marker_color=colors,
                text=[f"{g:+.1f}%" for g in zg_df["zg_gap"]],
                textposition="outside",
            ))
            fig_buf.add_hline(y=0, line_color="#f8fafc", line_width=1.5)
            fig_buf.add_hline(y=-5.0, line_dash="dot", line_color="#f59e0b", annotation_text="-5% 경계선")
            fig_buf.update_layout(
                title="9종목 감마 플립(Zero Gamma)까지 거리 (%) — 0% 위는 네거티브 감마 이탈",
                height=290,
                margin=dict(l=15, r=15, t=45, b=20),
                yaxis_title="현재가 대비 ZG 괴리 (%)",
                template="plotly_dark",
            )
            st.plotly_chart(fig_buf, use_container_width=True)

    st.caption("※ 옵션 평가 범례: 💎 저평가(IV ≤ HV20-5%p, 헤지 유리) · ⚖️ 적정 · 🔥 고평가(IV ≥ HV20+5%p, 과열)")

# ==================== TAB 2: 종목 정밀 분석 (자유 검색) ====================
with tab2:
    if "selected_ticker" not in st.session_state:
        st.session_state.selected_ticker = "QQQ"

    b_cols = st.columns(5)
    for idx, t in enumerate(CORE_TICKERS):
        if b_cols[idx % 5].button(
            t,
            key=f"btn_{t}",
            use_container_width=True,
            type="primary" if st.session_state.selected_ticker == t else "secondary",
        ):
            st.session_state.selected_ticker = t

    s_col, sb_col = st.columns([3, 1])
    typed = s_col.text_input(
        "티커 직접 검색",
        value=st.session_state.selected_ticker,
        label_visibility="collapsed",
        placeholder="아무 미국 티커 입력 (예: TSLA, AVGO, SPY, ORCL)",
    ).strip().upper()

    if sb_col.button("🔍 조회", use_container_width=True):
        if typed:
            st.session_state.selected_ticker = typed

    ticker = typed if typed else st.session_state.selected_ticker

    with st.spinner(f"{ticker} 주가·HV20 및 만기 목록 불러오는 중..."):
        meta = get_ticker_meta(ticker)

    if not meta:
        st.error(f"'{ticker}' 주가 데이터를 찾을 수 없습니다. 미국 상장 티커(예: NVDA, TSLA, SPY)인지 확인해 주세요.")
        st.stop()

    spot = meta["spot"]
    chg_pct = meta["chg_pct"]
    hv20 = meta["hv20"]
    expirations = meta["expirations"]

    if not expirations:
        st.warning(f"{ticker}은(는) 야후 파이낸스에서 조회 가능한 옵션 체인이 없습니다.")
        st.stop()

    c_top1, c_top2 = st.columns(2)
    c_top1.metric(f"{ticker} 현재가", f"${spot:,.2f}", f"{chg_pct:+.2f}%")

    default_exp = pick_default_expiry(expirations)
    default_idx = expirations.index(default_exp) if default_exp in expirations else 0
    ref_expiry = c_top2.selectbox("기준 만기일 (1σ·IV·스큐 기준)", expirations, index=default_idx)

    gex_mode = st.radio(
        "감마·옵션 벽 계산 기준",
        ["전 만기 통합 (0–45일 GEX)", "선택 만기 단독"],
        horizontal=True,
    )

    with st.spinner(f"{ticker} 옵션 감마·HV20·기간 구조 계산 중..."):
        if gex_mode.startswith("전 만기"):
            res = analyze_multi_expiry(
                ticker, spot, tuple(expirations), ref_expiry, targets=(2, 7, 14, 21, 30, 45), max_dte=45
            )
        else:
            calls, puts = fetch_option_chain(ticker, ref_expiry)
            res = analyze_single_expiry(spot, ref_expiry, calls, puts)

        term_df = analyze_term_structure(ticker, spot, tuple(expirations))

    if not res:
        st.error("옵션 체인 데이터를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.")
        st.stop()

    if res["holiday_fallback"]:
        st.info("휴장일 또는 장외 시간으로 일부 IV 값이 비어 있어 기본 변동성 보정을 적용했습니다.")

    # 핵심 6대 지표
    m1, m2, m3 = st.columns(3)
    cw_gap = (res["call_wall"] - spot) / spot * 100.0
    pw_gap = (res["put_wall"] - spot) / spot * 100.0
    m1.metric("Call Wall (상단 저항)", f"${res['call_wall']:,.1f}", f"{cw_gap:+.1f}%")

    if res["zero_gamma"] is not None:
        zg_gap = (res["zero_gamma"] - spot) / spot * 100.0
        m2.metric("Zero Gamma (감마 플립)", f"${res['zero_gamma']:,.1f}", f"{zg_gap:+.1f}%")
    else:
        m2.metric("Zero Gamma", "양의 감마" if res["net_gex"] >= 0 else "음의 감마", f"GEX {res['net_gex']:+.1f}M")

    m3.metric("Put Wall (하단 지지)", f"${res['put_wall']:,.1f}", f"{pw_gap:+.1f}%")

    m4, m5, m6 = st.columns(3)
    m4.metric(f"1σ 범위 ({ref_expiry}, D-{res['dte']})", f"±{res['em_pct']:.1f}%", f"${res['em_low']:,.1f} – ${res['em_high']:,.1f}")
    m5.metric("Max Pain / Net GEX", f"${res['max_pain']:,.1f}", f"GEX {res['net_gex']:+.1f}M")
    m6.metric("P/C (OI / 거래량)", f"{res['oi_pc']:.2f} / {res['vol_pc']:.2f}", f"OI {res['tot_oi']:,}")

    # [신규 5번] HV20 대비 ATM IV 고저평가 배지 & ±5% OTM 스큐 카드
    iv_badge, vrp, iv_desc = classify_iv_hv(res["atm_iv"], hv20)
    v1, v2, v3 = st.columns(3)
    v1.metric("ATM IV (기준 만기)", f"{res['atm_iv']:.1f}%", f"{ref_expiry}")
    if hv20 is not None:
        v2.metric(f"HV20 (실현변동성)", f"{hv20:.1f}%", f"VRP {vrp:+.1f}%p")
    else:
        v2.metric("HV20 (실현변동성)", "—", "데이터 부족")

    if res.get("skew_pt") is not None:
        sk = res["skew_pt"]
        sk_tag = "🛡️ 풋 우위(방어)" if sk >= 3.0 else ("🚀 콜 우위(추격)" if sk <= -3.0 else "⚖️ 스큐 중립")
        v3.metric("±5% OTM 스큐 (P–C)", f"{sk:+.1f}%p", sk_tag)
    else:
        v3.metric("±5% OTM 스큐", "—", "휴장/유동성 부족")

    if iv_badge.startswith("💎"):
        st.success(f"**옵션 가격 평가: {iv_badge}** — {iv_desc}")
    elif iv_badge.startswith("🔥"):
        st.warning(f"**옵션 가격 평가: {iv_badge}** — {iv_desc}")
    else:
        st.info(f"**옵션 가격 평가: {iv_badge}** — {iv_desc}")

    # 감마 레짐 배너
    regime_badge = classify_regime(spot, res["call_wall"], res["zero_gamma"], res["net_gex"])
    if regime_badge.startswith("🔴"):
        st.error(f"🔴 **네거티브 감마 구간** ({res['mode']}) — 딜러 헤지가 변동성을 증폭시키는 구간")
    elif regime_badge.startswith("🟠"):
        st.warning(f"🟠 **상단 콜월 밀착·돌파 구간** (Call Wall ${res['call_wall']:.1f} · {res['mode']}) — 추격 주의")
    else:
        st.success(f"🟢 **양의 감마 박스권** (${res['put_wall']:.1f} – ${res['call_wall']:.1f} · {res['mode']})")

    if ticker in TARGET_PLANS:
        plan = TARGET_PLANS[ticker]
        t1_txt = f"1차 ${plan['t1']} ({plan['q1']}주)" if plan["t1"] else "1차 없음"
        t2_txt = f"2차 ${plan['t2']} ({plan['q2']}주)" if plan["t2"] else "2차 없음"
        st.info(f"🎯 **내 목표 매도가 ({ticker}):** {t1_txt} · {t2_txt} | {plan['note']}")

    # 차트 1: 수평 옵션 채널 맵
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
            marker=dict(size=13, color=color, symbol=sym, line=dict(width=1.5, color="#0f172a")),
            text=[f"{label}<br>${val:,.1f}"], textposition="top center",
            hovertemplate=f"{label}: ${val:,.2f}<extra></extra>",
        ))

    fig_map.update_layout(
        title=f"가격 채널 맵 (파란 음영 = {ref_expiry} 1σ 범위)",
        height=210, margin=dict(l=12, r=12, t=45, b=20),
        yaxis=dict(visible=False, range=[-0.6, 0.95]),
        xaxis=dict(title="가격 ($)"),
        showlegend=False, template="plotly_dark",
    )
    st.plotly_chart(fig_map, use_container_width=True)

    # 차트 2: 행사가별 Net GEX 감마 프로파일
    view_df = res["near_df"]
    view_df = view_df[(view_df["strike"] >= spot * 0.80) & (view_df["strike"] <= spot * 1.20)]

    gex_colors = ["#22c55e" if v >= 0 else "#ef4444" for v in view_df["net_gex"]]
    fig_gex = go.Figure(go.Bar(
        x=view_df["strike"],
        y=view_df["net_gex"],
        marker_color=gex_colors,
        name="Net GEX ($M)",
        hovertemplate="행사가 $%{x:.1f}<br>Net GEX: %{y:+.2f}M<extra></extra>",
    ))
    fig_gex.add_hline(y=0, line_color="#94a3b8", line_width=1)
    fig_gex.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", annotation_text=f"현재가 ${spot:.1f}")
    if res["zero_gamma"] is not None:
        fig_gex.add_vline(x=res["zero_gamma"], line_dash="dot", line_color="#f59e0b", annotation_text="ZG")
    fig_gex.update_layout(
        title=f"{ticker} 행사가별 Net GEX 프로파일 ({res['mode']})",
        height=320, margin=dict(l=12, r=12, t=45, b=20),
        xaxis_title="행사가 ($)", yaxis_title="Net GEX ($M / 1% 변동)",
        template="plotly_dark",
    )
    st.plotly_chart(fig_gex, use_container_width=True)

    # 차트 3: 행사가별 콜/풋 미결제(OI) 벽
    fig_oi = go.Figure()
    fig_oi.add_trace(go.Bar(x=view_df["strike"], y=view_df["c_oi"], name="콜 OI (저항)", marker_color="#ef4444"))
    fig_oi.add_trace(go.Bar(x=view_df["strike"], y=-view_df["p_oi"], name="풋 OI (지지)", marker_color="#22c55e"))
    fig_oi.add_vline(x=spot, line_dash="dash", line_color="#f8fafc", annotation_text=f"${spot:.1f}")
    if res["zero_gamma"] is not None:
        fig_oi.add_vline(x=res["zero_gamma"], line_dash="dot", line_color="#f59e0b", annotation_text="ZG")
    fig_oi.update_layout(
        title=f"{ticker} 행사가별 콜/풋 미결제(OI) 벽 ({res['mode']})",
        barmode="relative", height=320,
        margin=dict(l=12, r=12, t=45, b=20),
        xaxis_title="행사가 ($)", yaxis_title="미결제 약정 (위: 콜 / 아래: 풋)",
        legend=dict(orientation="h", y=1.08),
        template="plotly_dark",
    )
    st.plotly_chart(fig_oi, use_container_width=True)

    # 차트 4 & 5: 만기별 IV 기간 구조 (HV20 기준선 오버레이) & P/C 비교
    if not term_df.empty and len(term_df) >= 2:
        st.subheader("📈 만기별 IV 기간 구조 & P/C 비교")

        iv_diffs = term_df["ATM IV(%)"].diff()
        if iv_diffs.max() >= 6.0:
            jump_idx = int(iv_diffs.idxmax())
            jump_row = term_df.loc[jump_idx]
            st.warning(
                f"⚡ **IV 절벽(이벤트 변동성 점프) 감지:** `{jump_row['만기일']}` 만기에서 "
                f"ATM IV가 직전 만기 대비 **+{iv_diffs.max():.1f}%p** 상승({jump_row['ATM IV(%)']:.1f}%)했습니다."
            )

        fig_iv = go.Figure(go.Scatter(
            x=term_df["만기일"],
            y=term_df["ATM IV(%)"],
            mode="lines+markers+text",
            name="ATM IV (%)",
            text=[f"{v:.1f}%" for v in term_df["ATM IV(%)"]],
            textposition="top center",
            line=dict(color="#38bdf8", width=3),
            marker=dict(size=9, color="#f8fafc", line=dict(width=2, color="#38bdf8")),
        ))
        if hv20 is not None:
            fig_iv.add_hline(
                y=hv20,
                line_dash="dash",
                line_color="#f59e0b",
                annotation_text=f"HV20 ({hv20:.1f}%)",
                annotation_position="bottom right",
            )
        fig_iv.update_layout(
            title=f"{ticker} 만기별 ATM IV (%) vs HV20 기준선",
            height=270, margin=dict(l=12, r=12, t=45, b=20),
            xaxis_title="만기일", yaxis_title="변동성 (%)",
            template="plotly_dark",
        )
        st.plotly_chart(fig_iv, use_container_width=True)

        fig_pc = go.Figure()
        fig_pc.add_trace(go.Bar(x=term_df["만기일"], y=term_df["거래량 P/C"], name="거래량 P/C", marker_color="#f59e0b"))
        fig_pc.add_trace(go.Bar(x=term_df["만기일"], y=term_df["미결제 P/C"], name="미결제 P/C", marker_color="#a855f7"))
        fig_pc.add_hline(y=1.0, line_dash="dash", line_color="#ef4444", annotation_text="1.0 (풋 우위 기준)")
        fig_pc.update_layout(
            title=f"{ticker} 만기별 P/C 비율 (단기 콜 vs 중기 풋 괴리 확인)",
            barmode="group", height=270,
            margin=dict(l=12, r=12, t=45, b=20),
            xaxis_title="만기일", yaxis_title="Put / Call 비율",
            legend=dict(orientation="h", y=1.1),
            template="plotly_dark",
        )
        st.plotly_chart(fig_pc, use_container_width=True)

        with st.expander("📅 만기별 요약 표 보기"):
            st.dataframe(term_df, use_container_width=True, hide_index=True)

    with st.expander(f"📋 주요 행사가 상세 표 ({', '.join(res['used_expiries'])})"):
        tbl = view_df[["strike", "c_oi", "p_oi", "c_vol", "p_vol", "net_gex"]].copy()
        tbl.columns = ["행사가($)", "콜 OI", "풋 OI", "콜 거래량", "풋 거래량", "Net GEX($M)"]
        st.dataframe(
            tbl.style.format({
                "행사가($)": "{:.1f}",
                "콜 OI": "{:,.0f}",
                "풋 OI": "{:,.0f}",
                "콜 거래량": "{:,.0f}",
                "풋 거래량": "{:,.0f}",
                "Net GEX($M)": "{:+.2f}",
            }),
            use_container_width=True,
            hide_index=True,
        )
