
import os
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen
from urllib.parse import urlencode

API_KEY = os.environ.get("FSS_API_KEY")
BASE_URL = "https://finlife.fss.or.kr/finlifeapi/"
DATA_DIR = Path("data")
RATES_FILE = DATA_DIR / "rates.json"
HISTORY_FILE = DATA_DIR / "rates-history.json"

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST).isoformat(timespec="seconds")

GROUPS = {
    "020000": "은행",
    "030300": "저축은행"
}

SERVICES = {
    "deposit": "depositProductsSearch",
    "saving": "savingProductsSearch"
}


def fetch_rates(kind, group):
    products = {}
    page = 1

    while True:
        params = urlencode({
            "auth": API_KEY,
            "topFinGrpNo": group,
            "pageNo": page
        })

        url = BASE_URL + SERVICES[kind] + ".json?" + params

        try:
            with urlopen(url, timeout=60) as response:
                result = json.load(response)["result"]
        except Exception as error:
            print("API 오류 유형:", type(error).__name__)
            print("HTTP 오류 코드:", getattr(error, "code", None))
            print("접속 오류 번호:", getattr(getattr(error, "reason", None), "errno", None))
            raise RuntimeError("금융감독원 API 호출 실패") from None

        if str(result.get("err_cd")) != "000":
            raise RuntimeError("API 응답 오류")

        bases = {
            (b["fin_co_no"], b["fin_prdt_cd"]): b
            for b in result["baseList"]
        }

        for option in result["optionList"]:
            key = (
                option["fin_co_no"],
                option["fin_prdt_cd"]
            )

            base = bases[key]

            if option.get("intr_rate") is None:
                continue

            product_id = "|".join([
                kind,
                group,
                *key,
                str(option["save_trm"]),
                option.get("intr_rate_type") or "",
                option.get("rsrv_type") or ""
            ])

            products[product_id] = {
                "id": product_id,
                "type": kind,
                "group": GROUPS[group],
                "bank": base["kor_co_nm"],
                "product": base["fin_prdt_nm"],
                "months": int(option["save_trm"]),
                "rate": option["intr_rate"],
                "max_rate": option.get("intr_rate2"),
                "rate_type": option.get("intr_rate_type_nm"),
                "saving_type": option.get("rsrv_type_nm"),
                "conditions": base.get("spcl_cnd"),
                "eligibility": base.get("join_member"),
                "disclosure_date": base.get("dcls_strt_day")
            }

        if page >= int(result["max_page_no"]):
            break

        page += 1

    if not products:
        raise RuntimeError("수집된 금리 데이터 없음")

    return products


def read_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    temp.replace(path)


def main():
    if not API_KEY:
        raise RuntimeError("FSS_API_KEY 미등록")

    DATA_DIR.mkdir(exist_ok=True)

    old = read_json(RATES_FILE, {})
    history = read_json(HISTORY_FILE, [])

    previous = {
        p["id"]: p
        for p in old.get("products", [])
    }

    current = {}

    for kind in SERVICES:
        for group in GROUPS:
            current.update(fetch_rates(kind, group))

    changes = []

    for key, item in current.items():
        before = previous.get(key)

        if before is None:
            item["last_changed"] = NOW

        elif any(
            before.get(field) != item.get(field)
            for field in ["rate", "max_rate"]
        ):
            item["last_changed"] = NOW

            changes.append({
                "detected_at": NOW,
                "bank": item["bank"],
                "product": item["product"],
                "months": item["months"],
                "id": key,
                "old_rate": before.get("rate"),
                "new_rate": item["rate"],
                "old_max_rate": before.get("max_rate"),
                "new_max_rate": item["max_rate"]
            })

        else:
            item["last_changed"] = before.get(
                "last_changed", NOW
            )

    history = changes + history

    data = {
        "source": "금융감독원 금융상품 한눈에",
        "source_url": "https://finlife.fss.or.kr/",
        "last_checked": NOW,
        "last_changed": (
            NOW if changes
            else old.get("last_changed")
        ),
        "count": len(current),
        "products": [
            current[key] for key in sorted(current)
        ]
    }

    save_json(RATES_FILE, data)
    save_json(HISTORY_FILE, history)

    print("금리 데이터 수집 완료")
    print("수집 건수:", len(current))
    print("금리 변경 건수:", len(changes))


if __name__ == "__main__":
    main()
