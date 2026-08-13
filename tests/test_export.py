from lead_agent.export import export_csv, export_xlsx


def test_exports_stable_reviewable_csv_and_xlsx(tmp_path):
    rows = [{
        "name": "华智智能物流系统有限公司",
        "score": 80,
        "public_email": "info@huazhi.example",
        "source_urls": "https://huazhi.example/cases",
        "last_crawled_at": "2026-08-12T00:00:00+00:00",
        "status": "pending_review",
    }]
    csv_path = tmp_path / "leads.csv"
    xlsx_path = tmp_path / "leads.xlsx"
    export_csv(rows, csv_path)
    export_xlsx(rows, xlsx_path)
    assert "华智智能物流系统有限公司" in csv_path.read_text(encoding="utf-8-sig")
    assert xlsx_path.exists() and xlsx_path.stat().st_size > 0
