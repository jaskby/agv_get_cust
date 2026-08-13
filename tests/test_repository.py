from lead_agent.models import Activity, Company, Evidence
from lead_agent.repository import LeadRepository


def test_repository_initializes_upserts_deduplicates_and_persists(tmp_path):
    db = tmp_path / "leads.sqlite3"
    repo = LeadRepository(db)
    repo.initialize()
    first = Company(name="华智智能物流系统有限公司", canonical_url="https://huazhi.example/", public_email="info@huazhi.example")
    key = repo.upsert_company(first)
    repo.add_tags(key, {"WMS", "WCS"})
    repo.add_evidence(Evidence(company_key=key, page_url="https://huazhi.example/cases", page_title="案例", evidence_type="case", matched_terms=["WMS"], excerpt="案例"))
    second = Company(name="华智智能物流系统有限公司", canonical_url="https://www.huazhi.example/", public_phone="021-12345678")
    assert repo.upsert_company(second) == key
    repo.update_status(key, "contacted")
    repo.add_activity(Activity(company_key=key, activity_type="电话", result="待回复", notes="首次沟通"))

    reopened = LeadRepository(db)
    row = reopened.get_company(key)
    assert row["public_email"] == "info@huazhi.example"
    assert row["public_phone"] == "021-12345678"
    assert set(reopened.get_tags(key)) == {"WMS", "WCS"}
    assert row["status"] == "contacted"
    assert len(reopened.list_evidence(key)) == 1
    assert len(reopened.list_activities(key)) == 1
