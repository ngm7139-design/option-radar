"""거래일마다 2번 GitHub Actions가 실행한다. 목록 종목의 옵션을 받아 option-data 브랜치 폴더에 저장한다.

계산은 app.py의 함수를 그대로 불러 쓴다 (화면을 그리는 부분은 실행하지 않는다).
  latest.json.gz      앱이 읽는 최신 묶음 (야후 옵션 지도 + OCC 미결제약정 + 하루 변화 + 마지막 장 거래량)
  oi/YYYY-MM-DD.json.gz  그날의 OCC 미결제약정 (하루 변화를 계산하는 기록)
  status.json         마지막 실행 결과 (사람이 보는 용도)
사용법: python tools/collect_options.py <저장 폴더>
"""
import ast
import gzip
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

KEEP_DAYS = 120      # 하루 기록을 두는 기간
DELTA_MAX_DTE = 200  # 하루 변화를 적는 만기 범위 (앱 표와 같다)


def load_app(path: Path) -> dict:
    """app.py에서 화면을 그리기 전까지의 함수·상수만 실행한다."""
    g = {"__name__": "option_radar_app"}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "watch_tickers":
            return g
        if not isinstance(node, ast.Expr):
            exec(compile(ast.Module([node], []), str(path), "exec"), g)
    raise RuntimeError("app.py에서 watch_tickers 줄을 찾지 못했습니다")


def read(path: Path) -> dict:
    try:
        return json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, ValueError, EOFError):
        return {}


def write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 9, mtime=0))


def changes(old: dict, new: dict, last_day: str) -> dict:
    """{종목: {만기: [[행사가, 콜 변화, 풋 변화], ...]}}. 두 날 모두 있던 만기만, 바뀐 행사가만."""
    out = {}
    for sym, now_rows in new.items():
        a = {(e, k): (c, p) for e, k, c, p in old.get(sym, [])}
        b = {(e, k): (c, p) for e, k, c, p in now_rows}
        both = {e for e, _ in a} & {e for e, _ in b}
        rows = {}
        for key in sorted(set(a) | set(b)):
            e, k = key
            if e not in both or e > last_day:
                continue
            (c0, p0), (c1, p1) = a.get(key, (0, 0)), b.get(key, (0, 0))
            if c1 != c0 or p1 != p0:
                rows.setdefault(e, []).append([k, c1 - c0, p1 - p0])
        if rows:  # 하나도 안 바뀌었으면 OCC가 아직 새 값을 내지 않은 것이라 적지 않는다
            out[sym] = rows
    return out


def next_expiries(g: dict, sym: str, occ: dict, entries: dict, day: str) -> list[str]:
    """그날 장이 끝난 뒤 남아 있는 가까운 만기들 (앱 표의 '가까운 만기'와 같은 규칙)"""
    if (occ.get(sym) or {}).get("df"):
        df = g["unpack"](occ[sym]["df"])
        total = (df["c_oi"] + df["p_oi"]).groupby(df["expiry"]).sum()
        days = sorted(e for e in total.index if total[e] > 0)
    else:
        days = ((entries.get(sym) or {}).get("chains") or {}).get("exps", [])
    return [e for e in days if e > day][:g["PILE_NEAR"]]


def day_volume(table, day: str, tz) -> list[list]:
    """그날 거래된 계약만 [행사가, 콜, 풋]. 야후는 그날 거래가 없던 계약에 며칠 전 거래량을 그대로 남겨 두므로 마지막 거래 시각으로 거른다."""
    d = date.fromisoformat(day)
    a = datetime(d.year, d.month, d.day, 9, 30, tzinfo=tz).timestamp()
    b = a + 7 * 3600
    rows = []
    for k, cv, pv, ct, pt in table[["strike", "c_vol", "p_vol", "c_traded", "p_traded"]].itertuples(index=False):
        c, p = (int(v) if a <= t <= b else 0 for v, t in ((cv, ct), (pv, pt)))
        if c or p:
            rows.append([float(k), c, p])
    return rows


def main(folder: Path, app_path: Path, tries: int = 3, wait: float = 60.0) -> dict:
    g = load_app(app_path)
    store, now = g["_market_store"](), datetime.now(g["US_TZ"])
    mark, symbols = g["last_data_change"](), list(g["DEFAULT_TICKERS"])
    old = read(folder / "latest.json.gz")
    same = old.get("form") == store["form"]
    entries = {s: e for s, e in old.get("entries", {}).items() if same and s in symbols}
    occ = {s: e for s, e in old.get("occ", {}).items() if same and s in symbols}
    due = [s for s in symbols if entries.get(s, {}).get("ts", 0) < mark]
    due_occ = [s for s in symbols if occ.get(s, {}).get("ts", 0) < mark]
    # 거래량은 마감 업데이트 때만 바꾼다. 장 시작 업데이트에서는 직전 장 것을 그대로 둔다.
    closing = datetime.fromtimestamp(mark, g["US_TZ"])
    vol = old.get("vol") or {}
    if closing.hour >= 16 and vol.get("day") != closing.date().isoformat():
        vol = {"day": closing.date().isoformat(), "by": {}}
    due_vol = [s for s in symbols if closing.hour >= 16 and s not in vol["by"]]
    if not due and not due_occ and not due_vol:
        print("이번 업데이트는 이미 저장돼 있습니다.")
        return old

    why, why_occ, why_vol = {}, {}, {}
    for n in range(tries):
        if n and (due or due_occ or due_vol):
            time.sleep(wait)
        store["rest"].clear()
        if due:
            why["시세"] = g["load_prices"](due, force=True)
        for sym in list(due):
            px = g["price_row"](sym)
            if not px:
                why[sym] = "주가 없음"
                continue
            chains, why[sym] = g["_yahoo_chains"](sym)
            entry = g["_make_entry"](sym, chains, "live", px["spot"], time.time(), px.get("hv20")) if chains else None
            if entry:
                entries[sym] = g["pack"](entry)
                due.remove(sym)
            elif why[sym] == "blocked":
                break
            time.sleep(min(wait, 1.0))
        for sym in list(due_occ):
            df, why_occ[sym] = g["_occ_table"](sym)
            if df is not None:
                occ[sym] = {"ts": time.time(), "df": g["pack"](df)}
                due_occ.remove(sym)
            elif why_occ[sym] == "none":  # 옵션이 없는 종목으로 확인됨
                occ[sym] = {"ts": time.time(), "df": None}
                due_occ.remove(sym)
            elif why_occ[sym] == "blocked":
                break
            time.sleep(min(wait, 1.0))
        for sym in list(due_vol):
            got, bad = {}, ""
            for e in next_expiries(g, sym, occ, entries, vol["day"]):
                table, state = g["_yahoo_chain"](sym, e, listed=True)
                if table is not None:
                    got[e] = day_volume(table[0], vol["day"], g["US_TZ"])
                elif state != "empty":
                    bad = state
                    break
                time.sleep(min(wait, 0.5))
            if got and not bad:
                vol["by"][sym] = got
                due_vol.remove(sym)
            why_vol[sym] = bad or "empty"
            if bad == "blocked":
                break
        if not due and not due_occ and not due_vol:
            break

    # 하루 기록: 미결제약정은 밤사이 한 번 바뀐다. 거래일 안(저녁 7시 전)에 받은 것만 그날 것으로 적고, 먼저 적은 값은 바꾸지 않는다.
    today = now.date().isoformat()
    if datetime.fromtimestamp(mark, g["US_TZ"]).date() == now.date() and now.hour < 19:
        path = folder / "oi" / f"{today}.json.gz"
        day = read(path)
        fresh = {s: [list(r) for r in g["unpack"](v["df"])[["expiry", "strike", "c_oi", "p_oi"]].itertuples(index=False)]
                 for s, v in occ.items() if v["df"] and v["ts"] >= mark and s not in day}
        if fresh:
            write(path, {**day, **fresh})
    files = sorted((folder / "oi").glob("*.json.gz"))
    for f in files:
        if f.name[:10] < (now.date() - timedelta(days=KEEP_DAYS)).isoformat():
            f.unlink()
    files = [f for f in files if f.exists()]
    delta = {}
    if len(files) >= 2:
        a, b = files[-2:]
        last_day = (date.fromisoformat(b.name[:10]) + timedelta(days=DELTA_MAX_DTE)).isoformat()
        delta = {"from": a.name[:10], "to": b.name[:10], "by": changes(read(a), read(b), last_day)}

    data = {"form": store["form"], "app": g["APP_VERSION"], "mark": mark, "saved": time.time(), "missing": sorted({*due, *due_vol}), "entries": entries, "occ": occ, "delta": delta, "vol": vol}
    write(folder / "latest.json.gz", data)
    status = {
        "실행(한국)": g["kst_text"](time.time(), "%Y-%m-%d %H:%M"), "업데이트 기준(한국)": g["kst_text"](mark, "%Y-%m-%d %H:%M"), "앱": g["APP_VERSION"],
        "야후 성공": [s for s in symbols if s not in due], "야후 실패": {s: why.get(s, "묻지 못함") for s in due}, "시세": why.get("시세", ""),
        "OCC 성공": [s for s in symbols if s not in due_occ], "OCC 실패": {s: why_occ.get(s, "묻지 못함") for s in due_occ},
        "거래량": {"장": vol.get("day"), "성공": [s for s in symbols if s in vol.get("by", {})], "실패": {s: why_vol.get(s, "묻지 못함") for s in due_vol}},
        "변동성": {s: f"{e['short']['atm_iv']:.1f}% / {e['long']['atm_iv']:.1f}%" + (" 추정" if e["short"].get("iv_est") else " 직접 계산" if e["short"].get("iv_how") else "") for s, e in entries.items()},
        "하루 변화": {"from": delta.get("from"), "to": delta.get("to"), "종목": sorted(delta.get("by", {}))},
    }
    (folder / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False, indent=1))
    return data


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(__file__).resolve().parent.parent / "app.py")
