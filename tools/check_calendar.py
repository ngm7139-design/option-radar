"""일정 파일을 올리기 전에 검사한다. 사용법: python tools/check_calendar.py <새 파일> [지금 올라가 있는 파일]

첫 파일 만들기: python tools/check_calendar.py --make <새 파일>   (app.py 안의 일정표를 그대로 옮긴다)
마감 브리핑 검사: python tools/check_calendar.py --briefing <briefing.json>
"""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect_options import load_app  # noqa: E402

MAX_CHANGES = 12  # 한 번에 이보다 많이 바뀌면 잘못 고친 것으로 보고 막는다
KEYWORDS = ("해제", "실적", "미확정")  # 앱이 제목에서 찾는 말


def compare(old: dict, new: dict, today: str) -> tuple[list[str], list[str]]:
    key = lambda e: (e.get("date", ""), e["title"])
    a, b = ({key(e): e for e in d["events"] + d["undated"]} for d in (old, new))
    gone, added = [k for k in a if k not in b], [k for k in b if k not in a]
    edited = [k for k in b if k in a and a[k] != b[k]]
    lines = [f"- 없앰 {k}" for k in gone] + [f"- 추가 {k}" for k in added] + [f"- 내용 수정 {k}" for k in edited]
    bad = []
    if len(gone) + len(added) + len(edited) > MAX_CHANGES:
        bad.append(f"한 번에 {len(gone) + len(added) + len(edited)}곳이 바뀜 (최대 {MAX_CHANGES})")
    if new["checked"] <= old["checked"]:
        bad.append("checked가 이전보다 늦지 않음")
    if (gone or added or edited or old["results"] != new["results"]) and new["log"][:1] == old["log"][:1]:
        bad.append("바꾼 내용을 log 맨 앞에 적지 않음")
    count = lambda d, w: sum(w in e["title"] for e in d["events"] if e["date"] >= today)
    for w in KEYWORDS[:2]:
        if count(new, w) < count(old, w) - 1:
            bad.append(f"제목에 '{w}'가 있는 앞으로의 일정이 {count(old, w)}개에서 {count(new, w)}개로 줄어듦")
    return bad, lines


if __name__ == "__main__":
    app = load_app(Path(__file__).resolve().parent.parent / "app.py")
    now = datetime.now(app["KST"])
    if sys.argv[1] == "--make":
        data = {"checked": f"{now:%Y-%m-%d %H:%M}", "events": app["EVENT_CALENDAR"], "undated": app["UNDATED_EVENTS"], "results": app["MACRO_RESULTS"], "log": []}
        Path(sys.argv[2]).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        sys.exit()
    if sys.argv[1] == "--briefing":
        b = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        errors = app["briefing_errors"](b)
        print("\n".join(f"❌ {e}" for e in errors) or "✅ 통과")
        sys.exit(bool(errors))
    new = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    errors, lines = app["calendar_errors"](new), []
    if not errors and new["checked"] > f"{now:%Y-%m-%d %H:%M}":
        errors.append("checked가 지금보다 늦음")
    if not errors and len(sys.argv) > 2:
        errors, lines = compare(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), new, f"{now:%Y-%m-%d}")
    print("\n".join(lines) or "바뀐 일정 없음")
    print("\n".join(f"❌ {e}" for e in errors) or "✅ 통과")
    sys.exit(bool(errors))
