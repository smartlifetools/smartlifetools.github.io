
import os
import json
import hashlib
import time
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from urllib.request import urlopen

# Smart Life Tools
# 세금 관련 법령 자동 확인 및 변경 이력 관리

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

LAWS_FILE = DATA / "tax-laws.json"
HISTORY_FILE = DATA / "tax-history.json"

OC = os.environ.get("LAW_API_OC", "").strip()

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST).isoformat(timespec="seconds")

BASE_URL = "https://www.law.go.kr/DRF/"

LAW_NAMES = [
    "소득세법",
    "소득세법 시행령",
    "지방세법",
    "조세특례제한법",
    "조세특례제한법 시행령"
]


def load_json(path, default):
    if not path.exists():
        return default

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)

    temp = path.with_suffix(".tmp")

    with temp.open("w", encoding="utf-8") as f:
        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=2
        )

    temp.replace(path)


def request_api(endpoint, params):
    params = dict(params)
    params["OC"] = OC
    params["type"] = "JSON"

    url = BASE_URL + endpoint + "?" + urlencode(params)

    for attempt in range(3):
        try:
            with urlopen(url, timeout=60) as response:
                result = json.loads(
                    response.read().decode("utf-8-sig")
                )

            if not isinstance(result, dict):
                raise ValueError("잘못된 API 응답")

            time.sleep(1)
            return result

        except Exception:
            if attempt == 2:
                raise RuntimeError(
                    "법령 API 호출 실패"
                ) from None

            time.sleep(3 * (attempt + 1))


def search_law(name):
    result = request_api(
        "lawSearch.do",
        {
            "target": "law",
            "query": name,
            "display": 100
        }
    )

    laws = result.get("LawSearch", {}).get("law", [])

    if isinstance(laws, dict):
        laws = [laws]

    matches = [
        item for item in laws
        if item.get("법령명한글", "").replace(" ", "")
        == name.replace(" ", "")
    ]

    if not matches:
        raise RuntimeError(
            f"법령 검색 실패: {name}"
        )

    today = datetime.now(KST).strftime("%Y%m%d")

    effective = [
        item for item in matches
        if str(item.get("시행일자", "99999999")) <= today
    ]

    if not effective:
        raise RuntimeError(
            f"현행 시행 법령 확인 실패: {name}"
        )

    effective.sort(
        key=lambda x: (
            str(x.get("시행일자", "")),
            str(x.get("공포일자", ""))
        ),
        reverse=True
    )

    return effective[0]


def get_law(name):
    item = search_law(name)

    mst = item.get("법령일련번호")

    if not mst:
        raise RuntimeError(
            f"법령 일련번호 확인 실패: {name}"
        )

    result = request_api(
        "lawService.do",
        {
            "target": "law",
            "MST": mst
        }
    )

    law = result.get("법령")

    if not isinstance(law, dict):
        raise RuntimeError(
            f"법령 본문 조회 실패: {name}"
        )

    articles = law.get("조문")
    supplementary = law.get("부칙", {})

    if not articles:
        raise RuntimeError(
            f"법령 조문 확인 실패: {name}"
        )

    content = {
        "articles": articles,
        "supplementary": supplementary
    }

    raw = json.dumps(
        content,
        ensure_ascii=False,
        sort_keys=True
    )

    fingerprint = hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()

    return {
        "name": name,
        "law_id": item.get("법령ID"),
        "mst": mst,
        "promulgation_date": item.get("공포일자"),
        "effective_date": item.get("시행일자"),
        "fingerprint": fingerprint,
        "content": content
    }


def main():
    if not OC:
        raise RuntimeError(
            "LAW_API_OC 인증정보가 없습니다."
        )

    old = load_json(LAWS_FILE, {})
    history = load_json(HISTORY_FILE, [])

    previous = {
        item["name"]: item
        for item in old.get("laws", [])
    }

    current = []
    changes = []

    for name in LAW_NAMES:
        print(f"법령 확인 중: {name}")

        item = get_law(name)
        before = previous.get(name)

        item["last_checked"] = NOW

        if before is None:
            item["last_changed"] = None
            item["first_collected"] = NOW

        else:
            item["first_collected"] = before.get(
                "first_collected", NOW
            )

            changed = (
                before.get("fingerprint")
                != item["fingerprint"]
                or before.get("effective_date")
                != item["effective_date"]
                or before.get("mst")
                != item["mst"]
            )

            if changed:
                item["last_changed"] = NOW

                changes.append({
                    "name": name,
                    "detected_at": NOW,
                    "old_mst": before.get("mst"),
                    "new_mst": item["mst"],
                    "old_effective_date": before.get(
                        "effective_date"
                    ),
                    "new_effective_date": item[
                        "effective_date"
                    ],
                    "old_fingerprint": before.get(
                        "fingerprint"
                    ),
                    "new_fingerprint": item[
                        "fingerprint"
                    ],
                    "status": "review_required"
                })

            else:
                item["last_changed"] = before.get(
                    "last_changed"
                )

        current.append(item)

    review_required = bool(
        changes or old.get("review_required", False)
    )

    data = {
        "source": "법제처 국가법령정보센터",
        "source_url": "https://www.law.go.kr/",
        "last_checked": NOW,
        "last_changed": (
            NOW if changes
            else old.get("last_changed")
        ),
        "review_required": review_required,
        "count": len(current),
        "laws": current
    }

    # 모든 법령 수집 성공 후에만 데이터 저장
    save_json(LAWS_FILE, data)
    save_json(HISTORY_FILE, changes + history)

    print("법령 데이터 수집 완료")
    print("수집 법령 수:", len(current))
    print("법령 변경 건수:", len(changes))
    print("검토 필요 여부:", review_required)


if __name__ == "__main__":
    main()
