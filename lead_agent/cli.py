from __future__ import annotations

import argparse
from pathlib import Path

from .config import load_seed_config
from .export import export_csv, export_xlsx
from .service import LeadAgent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="全国物流自动化集成商获客 Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-db", help="初始化本地数据库")
    init.add_argument("--db", default="data/leads.sqlite3")
    for name in ("crawl", "search"):
        command = sub.add_parser(name, help="采集并查询" if name == "crawl" else "只查询本地数据库")
        command.add_argument("--db", default="data/leads.sqlite3")
        command.add_argument("--query", required=True)
        command.add_argument("--limit", type=int, default=50)
        if name == "crawl":
            command.add_argument("--seeds", required=True)
    export = sub.add_parser("export", help="导出 CSV 或 Excel")
    export.add_argument("--db", default="data/leads.sqlite3")
    export.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init-db":
        LeadAgent(args.db)
        print(f"数据库已初始化：{args.db}")
        return 0
    agent = LeadAgent(args.db)
    if args.command == "crawl":
        seed_config = load_seed_config(args.seeds)
        report = agent.run(args.query, list(seed_config.seeds), seed_config.crawl)
        print(f"采集页面：{report.crawled_pages}，保存企业：{report.saved_companies}，跳过：{report.skipped_urls}，失败：{report.failures}")
        rows = report.matches or []
    elif args.command == "search":
        rows = agent.search(args.query, args.limit)
    else:
        rows = agent.repository.export_rows()
        output = Path(args.output)
        if output.suffix.lower() == ".csv":
            export_csv(rows, output)
        else:
            export_xlsx(rows, output)
        print(f"已导出 {len(rows)} 条线索：{output}")
        return 0
    for row in rows[:args.limit]:
        print(f"[{row.get('score', 0)}分] {row.get('name', '')} | {row.get('canonical_url', '')} | {', '.join(row.get('tags', [])) if isinstance(row.get('tags'), list) else row.get('tags', '')}")
    print(f"匹配企业：{len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
