from __future__ import annotations

import os
from pathlib import Path

from lead_agent.config import load_seed_config
from lead_agent.export import export_csv, export_xlsx
from lead_agent.service import LeadAgent


def render_app() -> None:
    try:
        import streamlit as st
    except ImportError as exc:
        raise RuntimeError("请先在虚拟环境中安装依赖：pip install -e '.[test]'") from exc

    st.set_page_config(page_title="集成商获客 Agent", layout="wide")
    st.title("全国物流自动化集成商获客 Agent")
    st.caption("只采集公开企业页面；联系方式需要人工核验，不代表对方已同意营销联系。")

    default_db = os.environ.get("LEAD_AGENT_DB", "data/leads.sqlite3")
    with st.sidebar:
        st.header("采集设置")
        db_path = st.text_input("数据库路径", default_db)
        seeds_path = st.text_input("公开网址配置", "seeds.yaml")
        max_score = st.number_input("最低评分", 0, 100, 0)
        limit = st.number_input("最多显示", 1, 500, 50)
        local_search = st.button("查询本地库", type="primary")
        crawl_search = st.button("采集并查询")

    query_text = st.text_area("告诉 Agent 你要找什么", "找全国做 WMS、WCS、立体库的系统集成商，优先汽车和锂电行业，评分 70 分以上。")
    agent = LeadAgent(db_path)
    rows = []
    if local_search:
        rows = agent.search(query_text, int(limit))
    if crawl_search:
        try:
            seed_config = load_seed_config(seeds_path)
            report = agent.run(query_text, list(seed_config.seeds), seed_config.crawl)
            rows = report.matches or []
            st.success(f"采集完成：页面 {report.crawled_pages} 个，保存企业 {report.saved_companies} 家，失败 {report.failures} 个")
        except Exception as exc:
            st.error(f"采集失败：{exc}")

    if max_score:
        rows = [row for row in rows if int(row.get("score", 0) or 0) >= int(max_score)]
    st.subheader(f"线索结果（{len(rows)} 家）")
    if rows:
        st.dataframe([
            {"企业": row.get("name", ""), "官网": row.get("canonical_url", ""), "区域": row.get("region", ""), "标签": ", ".join(row.get("tags", [])) if isinstance(row.get("tags"), list) else row.get("tags", ""), "评分": row.get("score", 0), "公开电话": row.get("public_phone", ""), "公开邮箱": row.get("public_email", ""), "状态": row.get("status", "")}
            for row in rows
        ], use_container_width=True)
        st.download_button("下载 CSV", export_csv_bytes(rows), "integrator_leads.csv", "text/csv")
        st.download_button("下载 Excel", export_xlsx_bytes(rows), "integrator_leads.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    else:
        st.info("请输入查询条件，选择“查询本地库”或“采集并查询”。")


def export_csv_bytes(rows: list[dict]) -> bytes:
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".csv") as file:
        export_csv(rows, file.name)
        return Path(file.name).read_bytes()


def export_xlsx_bytes(rows: list[dict]) -> bytes:
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".xlsx") as file:
        export_xlsx(rows, file.name)
        return Path(file.name).read_bytes()


if __name__ == "__main__":
    render_app()
