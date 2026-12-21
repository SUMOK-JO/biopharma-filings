"""collect.py 단위 테스트. 네트워크 없이 가짜 데이터로 검사한다."""

import time

import collect


def test_parse_dart_keeps_only_keyword_matches():
    raw = [
        {"rcept_no": "20261218000001", "corp_name": "가나바이오",
         "report_nm": "투자판단관련주요경영사항   (기술이전 계약 체결)",
         "rcept_dt": "20261218"},
        {"rcept_no": "20261218000002", "corp_name": "다라전자",
         "report_nm": "분기보고서", "rcept_dt": "20261218"},
    ]
    records = collect.parse_dart(raw)
    assert len(records) == 1
    record = records[0]
    assert record["id"] == "DART:20261218000001"
    assert record["date"] == "2026-12-18"
    assert record["title"] == "투자판단관련주요경영사항 (기술이전 계약 체결)"
    assert record["category"] == "기술이전"
    assert record["url"].endswith("rcpNo=20261218000001")


def test_parse_fda_filters_by_keyword_and_uses_https():
    published = time.strptime("2026-12-18", "%Y-%m-%d")
    entries = [
        {"title": "FDA Approves First Treatment for X",
         "link": "http://www.fda.gov/a", "published_parsed": published},
        {"title": "FDA Updates Website", "link": "http://www.fda.gov/b",
         "published_parsed": published},
    ]
    records = collect.parse_fda(entries)
    assert len(records) == 1
    assert records[0]["url"] == "https://www.fda.gov/a"
    assert records[0]["date"] == "2026-12-18"
    assert records[0]["category"] == "approves"


def test_ticker_to_cik_maps_only_watchlist():
    tickers_json = {
        "0": {"cik_str": 875045, "ticker": "BIIB", "title": "BIOGEN INC."},
        "1": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    }
    assert collect.ticker_to_cik(tickers_json, ["BIIB"]) == {"BIIB": 875045}


def test_parse_sec_keeps_recent_8k_with_target_items():
    submission = {
        "cik": "0000875045",
        "name": "BIOGEN INC.",
        "filings": {"recent": {
            "form": ["8-K", "8-K", "10-Q", "8-K"],
            "filingDate": ["2026-12-18", "2026-12-17", "2026-12-17",
                           "2026-11-01"],
            "items": ["1.01,9.01", "2.02,9.01", "", "8.01"],
            "accessionNumber": ["0000875045-26-000101",
                                "0000875045-26-000102",
                                "0000875045-26-000103",
                                "0000875045-26-000090"],
            "primaryDocument": ["a.htm", "b.htm", "c.htm", "d.htm"],
        }},
    }
    records = collect.parse_sec([submission], since="2026-12-15")
    assert len(records) == 1
    record = records[0]
    assert record["id"] == "SEC:0000875045-26-000101"
    assert record["category"] == "중요 계약 체결"
    assert record["url"] == ("https://www.sec.gov/Archives/edgar/data/"
                             "875045/000087504526000101/a.htm")


def test_parse_clinicaltrials_excludes_phase_na():
    studies = [
        {"protocolSection": {
            "identificationModule": {"nctId": "NCT1", "briefTitle": "Drug A"},
            "statusModule": {
                "studyFirstPostDateStruct": {"date": "2026-12-18"}},
            "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Co A"}},
            "designModule": {"phases": ["PHASE2", "PHASE3"]},
        }},
        {"protocolSection": {
            "identificationModule": {"nctId": "NCT2", "briefTitle": "Jelly"},
            "statusModule": {
                "studyFirstPostDateStruct": {"date": "2026-12-18"}},
            "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Co B"}},
            "designModule": {"phases": ["NA"]},
        }},
    ]
    records = collect.parse_clinicaltrials(studies)
    assert [r["id"] for r in records] == ["CT:NCT1"]
    assert records[0]["category"] == "PHASE2/PHASE3"


def test_merge_records_dedupes_and_keeps_first_collected_at():
    existing = [{"id": "A", "date": "2026-12-17",
                 "collected_at": "2026-12-17T00:00:00+00:00"}]
    new = [{"id": "A", "date": "2026-12-17"},
           {"id": "B", "date": "2026-12-18"}]
    merged, added = collect.merge_records(existing, new,
                                          "2026-12-18T00:00:00+00:00")
    assert added == 1
    assert [r["id"] for r in merged] == ["B", "A"]
    assert merged[1]["collected_at"] == "2026-12-17T00:00:00+00:00"


def test_save_and_load_store_roundtrip(tmp_path):
    path = tmp_path / "data" / "items.json"
    records = [{"id": "가", "date": "2026-12-18"}]
    collect.save_store(records, path=str(path))
    assert collect.load_store(path=str(path)) == records
