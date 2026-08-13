from lead_agent.extraction import extract_page
from lead_agent.scoring import score_company
from lead_agent.models import Company


def test_score_breakdown_is_capped_and_sums_to_100(sample_html):
    page = extract_page("https://integrator.example/", sample_html)
    company = Company(name=page.company_name, canonical_url="https://integrator.example/", public_phone=page.public_phone, public_email=page.public_email)
    score, breakdown = score_company(company, page.tags, page.evidences)
    assert 0 <= score <= 100
    assert sum(breakdown.values()) == score
    assert breakdown["public_contact"] == 5
    assert breakdown["target_industry"] == 15
    assert breakdown["project_case"] == 10
