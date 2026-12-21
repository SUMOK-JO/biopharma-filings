"""사이트용 1차 출처 수집기.

DART, FDA, SEC EDGAR, ClinicalTrials.gov에서 제약바이오 관련 항목을 모아
같은 형식의 레코드로 바꾼 뒤 data/items.json에 누적 저장한다.
뉴스 출처는 사용하지 않는다.
"""

import json
import os
import time
from datetime import date, datetime, timedelta, timezone

import feedparser
import requests
from dotenv import load_dotenv

load_dotenv()
DART_API_KEY = os.getenv("DART_API_KEY")
# SEC는 자동 요청에 "이름 이메일" 형식의 User-Agent를 요구한다.
SEC_USER_AGENT = os.getenv("SEC_USER_AGENT")

STORE_PATH = os.path.join("data", "items.json")
# 기본 3일. 첫 수집이나 검증할 때는 환경변수로 기간을 늘릴 수 있다.
LOOKBACK_DAYS = int(os.getenv("LOOKBACK_DAYS", "3"))
REQUEST_TIMEOUT = 15

DART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
DART_VIEW_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
DART_KEYWORDS = [
    "기술수출", "라이선스아웃", "기술이전", "오픈이노베이션", "희귀질환치료제 지정",
    "라이선스인", "기술도입", "공동연구개발", "실시권", "옵션계약",
]

FDA_RSS_URL = (
    "https://www.fda.gov/about-fda/contact-fda/stay-informed/"
    "rss-feeds/press-releases/rss.xml"
)
FDA_KEYWORDS = [
    "approves", "orphan drug", "rare disease", "breakthrough therapy",
    "accelerated approval", "priority review", "fast track designation",
    "biologics license", "gene therapy", "cell therapy",
]

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SEC_FILING_URL = (
    "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
)
SEC_WATCHLIST = [
    "PFE", "MRK", "LLY", "JNJ", "ABBV", "BMY",
    "AMGN", "GILD", "BIIB", "REGN", "VRTX", "MRNA",
]
# 8-K 항목 번호 중 사이트에 싣는 것만 고른다.
SEC_8K_ITEMS = {
    "1.01": "중요 계약 체결",
    "7.01": "공정공시(Reg FD)",
    "8.01": "기타 중요 사항",
}
SEC_REQUEST_INTERVAL = 0.2  # 초당 10회 제한보다 충분히 느리게 요청

CT_STUDIES_URL = "https://clinicaltrials.gov/api/v2/studies"
CT_CONDITION = "rare disease"
CT_FIELDS = "NCTId,BriefTitle,StudyFirstPostDate,LeadSponsorName,Phase"
CT_ALLOWED_PHASES = {"EARLY_PHASE1", "PHASE1", "PHASE2", "PHASE3", "PHASE4"}


def clean_text(text):
    """연속된 공백과 줄바꿈을 공백 하나로 줄인다."""
    return " ".join(str(text).split())


def make_record(source, item_id, item_date, company, title, url, category):
    return {
        "id": f"{source}:{item_id}",
        "source": source,
        "date": item_date,
        "company": clean_text(company),
        "title": clean_text(title),
        "url": url,
        "category": category,
    }


# ---------- DART ----------

def fetch_dart(today):
    if not DART_API_KEY:
        print("DART_API_KEY 없음: DART 수집을 건너뜀")
        return []

    bgn_de = (today - timedelta(days=LOOKBACK_DAYS)).strftime("%Y%m%d")
    end_de = today.strftime("%Y%m%d")
    items = []
    page_no = 1
    while True:
        params = {
            "crtfc_key": DART_API_KEY,
            "bgn_de": bgn_de,
            "end_de": end_de,
            "page_no": page_no,
            "page_count": 100,
        }
        try:
            res = requests.get(DART_LIST_URL, params=params,
                               timeout=REQUEST_TIMEOUT)
            res.raise_for_status()
            data = res.json()
        except requests.exceptions.RequestException as e:
            print(f"DART 요청 실패: {e}")
            break

        if data.get("status") != "000":
            print(f"DART 응답: {data.get('status')} {data.get('message')}")
            break

        items.extend(data.get("list", []))
        if page_no >= data.get("total_page", 1):
            break
        page_no += 1
    return items


def parse_dart(raw_items):
    records = []
    for item in raw_items:
        report_nm = clean_text(item.get("report_nm", ""))
        matched = [kw for kw in DART_KEYWORDS if kw in report_nm]
        if not matched:
            continue
        rcept_dt = item.get("rcept_dt", "")
        item_date = f"{rcept_dt[:4]}-{rcept_dt[4:6]}-{rcept_dt[6:8]}"
        records.append(make_record(
            source="DART",
            item_id=item["rcept_no"],
            item_date=item_date,
            company=item.get("corp_name", ""),
            title=report_nm,
            url=DART_VIEW_URL.format(rcept_no=item["rcept_no"]),
            category=matched[0],
        ))
    return records


# ---------- FDA ----------

def fetch_fda():
    feed = feedparser.parse(FDA_RSS_URL)
    if feed.bozo and not feed.entries:
        print(f"FDA RSS 요청 실패: {feed.bozo_exception}")
    return feed.entries


def parse_fda(entries):
    records = []
    for entry in entries:
        title = entry.get("title", "")
        matched = [kw for kw in FDA_KEYWORDS if kw in title.lower()]
        if not matched:
            continue
        published = entry.get("published_parsed")
        if published is None:
            continue
        link = entry.get("link", "").replace("http://", "https://", 1)
        records.append(make_record(
            source="FDA",
            item_id=link,
            item_date=time.strftime("%Y-%m-%d", published),
            company="U.S. FDA",
            title=title,
            url=link,
            category=matched[0],
        ))
    return records


# ---------- SEC EDGAR ----------

def sec_get(url):
    res = requests.get(url, headers={"User-Agent": SEC_USER_AGENT},
                       timeout=REQUEST_TIMEOUT)
    res.raise_for_status()
    time.sleep(SEC_REQUEST_INTERVAL)
    return res.json()


def ticker_to_cik(tickers_json, tickers):
    """SEC 공식 티커 목록에서 관심 종목의 CIK 번호를 찾는다."""
    wanted = set(tickers)
    return {
        row["ticker"]: row["cik_str"]
        for row in tickers_json.values()
        if row["ticker"] in wanted
    }


def fetch_sec():
    if not SEC_USER_AGENT:
        print("SEC_USER_AGENT 없음: SEC 수집을 건너뜀")
        return []

    try:
        cik_map = ticker_to_cik(sec_get(SEC_TICKERS_URL), SEC_WATCHLIST)
    except requests.exceptions.RequestException as e:
        print(f"SEC 티커 목록 요청 실패: {e}")
        return []

    submissions = []
    for ticker, cik in cik_map.items():
        try:
            submissions.append(sec_get(SEC_SUBMISSIONS_URL.format(cik=cik)))
        except requests.exceptions.RequestException as e:
            print(f"SEC 제출 목록 요청 실패({ticker}): {e}")
    return submissions


def parse_sec(submissions, since):
    records = []
    for sub in submissions:
        cik = int(sub["cik"])
        recent = sub["filings"]["recent"]
        for i, form in enumerate(recent["form"]):
            if form != "8-K" or recent["filingDate"][i] < since:
                continue
            items = recent["items"][i].split(",")
            matched = [SEC_8K_ITEMS[x] for x in items if x in SEC_8K_ITEMS]
            if not matched:
                continue
            accession = recent["accessionNumber"][i]
            records.append(make_record(
                source="SEC",
                item_id=accession,
                item_date=recent["filingDate"][i],
                company=sub["name"],
                title=f"8-K: {', '.join(matched)}",
                url=SEC_FILING_URL.format(
                    cik=cik,
                    accession=accession.replace("-", ""),
                    document=recent["primaryDocument"][i],
                ),
                category=matched[0],
            ))
    return records


# ---------- ClinicalTrials.gov ----------

def fetch_clinicaltrials(since):
    params = {
        "query.cond": CT_CONDITION,
        "filter.advanced": (
            f"AREA[StudyFirstPostDate]RANGE[{since},MAX] "
            "AND AREA[StudyType]INTERVENTIONAL"
        ),
        "sort": "StudyFirstPostDate:desc",
        "fields": CT_FIELDS,
        "pageSize": 100,
    }
    try:
        res = requests.get(CT_STUDIES_URL, params=params,
                           timeout=REQUEST_TIMEOUT)
        res.raise_for_status()
        return res.json().get("studies", [])
    except requests.exceptions.RequestException as e:
        print(f"ClinicalTrials.gov 요청 실패: {e}")
        return []


def parse_clinicaltrials(studies):
    records = []
    for study in studies:
        section = study.get("protocolSection", {})
        phases = section.get("designModule", {}).get("phases", [])
        allowed = [p for p in phases if p in CT_ALLOWED_PHASES]
        if not allowed:
            continue
        ident = section.get("identificationModule", {})
        nct_id = ident.get("nctId")
        sponsor = section.get("sponsorCollaboratorsModule", {})
        status = section.get("statusModule", {})
        records.append(make_record(
            source="CT",
            item_id=nct_id,
            item_date=status["studyFirstPostDateStruct"]["date"],
            company=sponsor.get("leadSponsor", {}).get("name", ""),
            title=ident.get("briefTitle", ""),
            url=f"https://clinicaltrials.gov/study/{nct_id}",
            category="/".join(allowed),
        ))
    return records


# ---------- 저장 ----------

def load_store(path=STORE_PATH):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def merge_records(existing, new_records, collected_at):
    """id 기준으로 중복을 없애고, 처음 수집한 시각은 그대로 유지한다."""
    merged = {record["id"]: record for record in existing}
    added = 0
    for record in new_records:
        if record["id"] in merged:
            continue
        merged[record["id"]] = {**record, "collected_at": collected_at}
        added += 1
    ordered = sorted(merged.values(), key=lambda r: (r["date"], r["id"]),
                     reverse=True)
    return ordered, added


def save_store(records, path=STORE_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)


def main():
    today = date.today()
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()

    collected = {
        "DART": parse_dart(fetch_dart(today)),
        "FDA": parse_fda(fetch_fda()),
        "SEC": parse_sec(fetch_sec(), since),
        "CT": parse_clinicaltrials(fetch_clinicaltrials(since)),
    }
    for source, records in collected.items():
        print(f"{source}: {len(records)}건")

    new_records = [r for records in collected.values() for r in records]
    collected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store, added = merge_records(load_store(), new_records, collected_at)
    save_store(store)
    print(f"신규 {added}건 추가, 누적 {len(store)}건 → {STORE_PATH}")


if __name__ == "__main__":
    main()
