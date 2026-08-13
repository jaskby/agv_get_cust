from lead_agent.extraction import extract_page


def test_extracts_company_facts_tags_evidence_and_internal_links(sample_html):
    page = extract_page("https://integrator.example/", sample_html)
    assert page.company_name == "华智智能物流系统有限公司"
    assert page.public_phone == "021-12345678"
    assert page.public_email == "info@huazhi.example"
    assert page.tags >= {"AGV", "WMS", "WCS", "立体库"}
    assert any(e.evidence_type == "case" for e in page.evidences)
    assert "https://integrator.example/about" in page.internal_links
    assert "https://outside.example/" not in page.internal_links
    assert all(e.page_url == "https://integrator.example/" for e in page.evidences)


def test_prefers_explicit_tel_link_and_does_not_treat_filing_number_as_phone():
    html = """
    <html><head><title>通天晓官网-WMS仓储管理系统</title></head><body>
    <h1>数字化供应链解决方案</h1><h2>产品中心</h2>
    <p>沪ICP备12001270号</p><a href="tel:021-61234567">联系我们</a>
    </body></html>
    """
    page = extract_page("https://example.com/", html)
    assert page.company_name == "数字化供应链解决方案"
    assert page.public_phone == "021-61234567"


def test_rejects_common_placeholder_phone_number():
    html = '<html><title>示例公司</title><body><a href="tel:010-88888888">010-88888888</a></body></html>'
    page = extract_page("https://example.com/", html)
    assert page.public_phone == ""
