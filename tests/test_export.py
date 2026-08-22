import csv

from openpyxl import load_workbook

from lead_agent.export import EXPORT_COLUMNS, export_csv, export_xlsx
from lead_agent.models import Company, Evidence
from lead_agent.query_parser import LeadQuery
from lead_agent.repository import LeadRepository


EXPECTED_EXPORT_COLUMNS = [
    "name",
    "canonical_url",
    "region",
    "province",
    "city",
    "tags",
    "description",
    "public_phone",
    "public_email",
    "contact_form_url",
    "score",
    "score_breakdown_json",
    "verification_status",
    "sales_stage",
    "assigned_user",
    "last_contact_at",
    "next_action_at",
    "notes",
    "source_urls",
    "last_crawled_at",
    "data_use_note",
]


def test_export_columns_are_exact_and_direct_exports_add_disclaimer(tmp_path):
    rows = [
        {
            "name": "目标企业",
            "sales_stage": "interested",
            "assigned_user": "小林",
            "last_contact_at": "2026-08-13",
            "next_action_at": "2026-08-20",
            "source_urls": "https://target.example/about",
            "password_hash": "never-export",
            "session_token": "also-never-export",
        }
    ]

    csv_path = export_csv(rows, tmp_path / "leads.csv")
    output = csv_path.read_text(encoding="utf-8-sig")

    assert EXPORT_COLUMNS == EXPECTED_EXPORT_COLUMNS
    assert list(csv.reader(output.splitlines()))[0] == EXPECTED_EXPORT_COLUMNS
    assert "sales_stage" in output
    assert "source_urls" in output
    assert "never-export" not in output
    assert "also-never-export" not in output
    assert "信息来自公开企业页面，需要人工核验，不代表对方已同意营销联系。" in output


def test_csv_and_xlsx_escape_spreadsheet_formulas_consistently(tmp_path):
    rows = [
        {
            "name": "=2+2",
            "description": "+SUM(A1:A2)",
            "public_phone": "-1+2",
            "public_email": "@IMPORTXML(example)",
            "notes": "\t=HYPERLINK(\"https://evil.example\")",
            "contact_form_url": "\x01=CMD()",
            "region": "\x80=CMD()",
            "canonical_url": "https://safe.example/path",
        }
    ]
    csv_path = export_csv(rows, tmp_path / "safe.csv")
    xlsx_path = export_xlsx(rows, tmp_path / "safe.xlsx")

    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_row = next(csv.DictReader(handle))
    sheet = load_workbook(xlsx_path, data_only=False).active
    xlsx_row = dict(zip(EXPECTED_EXPORT_COLUMNS, next(sheet.iter_rows(min_row=2, values_only=True))))

    for column in (
        "name",
        "description",
        "public_phone",
        "public_email",
        "notes",
        "contact_form_url",
        "region",
    ):
        assert csv_row[column].startswith("'")
        assert xlsx_row[column] == csv_row[column]
    assert csv_row["canonical_url"] == "https://safe.example/path"
    assert xlsx_row["canonical_url"] == "https://safe.example/path"


def test_repository_export_uses_matched_ids_and_excludes_blocked_by_default(tmp_path):
    repository = LeadRepository(tmp_path / "leads.sqlite3")
    repository.initialize()
    user_id = repository.create_user("sales", "小林", "hash", "sales", True, False)
    target_id = repository.upsert_company(
        Company(
            name="目标企业",
            canonical_url="https://target.example",
            score=82,
            score_breakdown={"capability": 40},
        )
    )
    blocked_id = repository.upsert_company(
        Company(name="安全锁企业", canonical_url="https://blocked-export.example", score=90)
    )
    repository.add_tags(target_id, {"AGV", "汽车"})
    repository.add_evidence(
        Evidence(
            company_key=str(target_id),
            page_url="https://target.example/cases",
            excerpt="AGV 汽车项目",
        )
    )
    repository.set_contact_blocked(blocked_id, True)
    with repository.transaction() as db:
        db.execute(
            "UPDATE companies SET assigned_user_id = ?, sales_stage = 'interested' WHERE id = ?",
            (user_id, target_id),
        )

    rows = repository.export_rows(
        filters={"company_ids": [blocked_id, target_id]}
    )
    rows_with_blocked = repository.export_rows(
        filters={"company_ids": [blocked_id, target_id]}, include_blocked=True
    )

    assert [row["name"] for row in rows] == ["目标企业"]
    assert [row["name"] for row in rows_with_blocked] == ["安全锁企业", "目标企业"]
    assert rows[0]["assigned_user"] == "小林"
    assert rows[0]["sales_stage"] == "interested"
    assert rows[0]["tags"] == "AGV, 汽车"
    assert rows[0]["source_urls"] == "https://target.example/cases"
    assert rows[0]["score_breakdown_json"] == '{"capability": 40}'
    assert "contact_blocked" not in rows[0]
    assert "password_hash" not in rows[0]


def test_repository_export_applies_standard_lead_query_filters(tmp_path):
    repository = LeadRepository(tmp_path / "query-filters.sqlite3")
    repository.initialize()
    company_ids = {}
    specs = [
        ("合格甲", 90, "华东", "江苏", "苏州", "interested", {"AGV", "WMS"}, False),
        ("合格乙", 80, "华东", "江苏", "苏州", "interested", {"AGV", "WMS"}, False),
        ("安全锁合格", 95, "华东", "江苏", "苏州", "interested", {"AGV", "WMS"}, True),
        ("缺少标签", 99, "华东", "江苏", "苏州", "interested", {"AGV"}, False),
        ("命中排除标签", 99, "华东", "江苏", "苏州", "interested", {"AGV", "WMS", "无人叉车"}, False),
        ("错误地区", 99, "华南", "广东", "深圳", "interested", {"AGV", "WMS"}, False),
        ("错误省份", 99, "华东", "浙江", "苏州", "interested", {"AGV", "WMS"}, False),
        ("错误城市", 99, "华东", "江苏", "南京", "interested", {"AGV", "WMS"}, False),
        ("错误阶段", 99, "华东", "江苏", "苏州", "pending", {"AGV", "WMS"}, False),
        ("排除阶段", 99, "华东", "江苏", "苏州", "won", {"AGV", "WMS"}, False),
        ("低评分", 60, "华东", "江苏", "苏州", "interested", {"AGV", "WMS"}, False),
    ]
    for index, (name, score, region, province, city, stage, tags, blocked) in enumerate(specs):
        company_id = repository.upsert_company(
            Company(
                name=name,
                canonical_url=f"https://query-{index}.example",
                score=score,
                region=region,
                province=province,
                city=city,
            )
        )
        repository.add_tags(company_id, tags)
        repository.set_contact_blocked(company_id, blocked)
        company_ids[name] = company_id
        with repository.transaction() as db:
            db.execute(
                "UPDATE companies SET sales_stage = ? WHERE id = ?",
                (stage, company_id),
            )

    query = LeadQuery(
        raw_query="",
        required_tags={"AGV", "WMS"},
        preferred_industries={"汽车"},
        regions={"华东"},
        provinces={"江苏"},
        cities={"苏州"},
        stages={"interested", "won"},
        exclude_stages={"won"},
        exclude_tags={"无人叉车"},
        min_score=70,
        nationwide=True,
        limit=2,
    )

    rows = repository.export_rows(filters=query.as_filters())
    rows_with_blocked = repository.export_rows(
        filters=query.as_filters(), include_blocked=True
    )

    assert [row["name"] for row in rows] == ["合格甲", "合格乙"]
    assert [row["name"] for row in rows_with_blocked] == ["安全锁合格", "合格甲"]
    assert repository.export_rows(filters={**query.as_filters(), "limit": 0}) == []


def test_repository_export_keeps_legacy_scalar_status_and_region_filters(tmp_path):
    repository = LeadRepository(tmp_path / "legacy-filters.sqlite3")
    repository.initialize()
    matching_id = repository.upsert_company(
        Company(name="旧筛选命中", canonical_url="https://legacy-match.example", region="华东")
    )
    other_id = repository.upsert_company(
        Company(name="旧筛选排除", canonical_url="https://legacy-other.example", region="华南")
    )
    with repository.transaction() as db:
        db.execute("UPDATE companies SET status = 'qualified' WHERE id = ?", (matching_id,))
        db.execute("UPDATE companies SET status = 'qualified' WHERE id = ?", (other_id,))

    rows = repository.export_rows(filters={"status": "qualified", "region": "华东"})

    assert [row["name"] for row in rows] == ["旧筛选命中"]


def test_repository_export_batches_tags_and_evidence_with_bounded_connections(
    tmp_path,
    monkeypatch,
):
    repository = LeadRepository(tmp_path / "bounded-export.sqlite3")
    repository.initialize()
    company_ids = []
    for index in range(30):
        company_id = repository.upsert_company(
            Company(
                name=f"批量导出企业{index}",
                canonical_url=f"https://bounded-export-{index}.example",
                score=100 - index,
            )
        )
        repository.add_tags(company_id, {"AGV", f"标签{index}"})
        repository.add_evidence(
            Evidence(
                company_key=str(company_id),
                page_url=f"https://bounded-export-{index}.example/source",
            )
        )
        company_ids.append(company_id)

    connection_count = 0
    enrichment_selects = []
    original_connect = repository._connect

    def counted_connect():
        nonlocal connection_count
        connection_count += 1
        connection = original_connect()
        connection.set_trace_callback(
            lambda statement: enrichment_selects.append(statement)
            if statement.lstrip().upper().startswith("SELECT")
            and any(
                table in statement.upper()
                for table in ("COMPANY_TAGS", "EVIDENCES")
            )
            else None
        )
        return connection

    monkeypatch.setattr(repository, "_connect", counted_connect)

    rows = repository.export_rows(filters={"company_ids": company_ids})

    assert len(rows) == 30
    assert connection_count <= 4
    assert len(enrichment_selects) == 2
    assert rows[0]["tags"]
    assert rows[0]["source_urls"].endswith("/source")
