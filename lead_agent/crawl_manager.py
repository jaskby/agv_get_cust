from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from threading import Lock, Thread
from typing import Any
from urllib.parse import urlparse

from .config import SeedSource
from .policy import validate_public_seed_url
from .repository import ActiveCrawlRunError, LeadRepository
from .service import LeadAgent


class CrawlAlreadyRunning(RuntimeError):
    pass


@dataclass(frozen=True)
class _QueuedSeed:
    source_id: int | None
    seed: SeedSource


class CrawlManager:
    def __init__(
        self,
        repository: LeadRepository,
        runner: Callable[..., Any] | None = None,
        url_validator: Callable[[str], str] = validate_public_seed_url,
    ) -> None:
        self.repository = repository
        self._runner = runner or self._production_runner
        self._url_validator = url_validator
        self._lock = Lock()
        self._worker: Thread | None = None
        self._worker_run_id: int | None = None

    def start(
        self,
        source_ids: Iterable[int],
        requested_by_user_id: int,
    ) -> int:
        ids = _ordered_ids(source_ids)
        sources = self.repository.list_crawl_sources(
            ids if ids else None,
            enabled_only=True,
        )
        if ids and len(sources) != len(ids):
            raise ValueError("采集入口不存在或已停用")
        if not sources:
            raise ValueError("没有已启用的采集入口")
        queued = [
            _QueuedSeed(
                int(source["id"]),
                SeedSource(
                    str(source["url"]),
                    str(source["name"]),
                    str(source["source_type"]),
                ),
            )
            for source in sources
        ]
        return self._start_queued(queued, requested_by_user_id)

    def retry_failures(
        self,
        run_id: int,
        requested_by_user_id: int,
    ) -> int:
        failures = self.repository.list_crawl_failures(run_id)
        if not failures:
            raise ValueError("该次采集没有可重试的失败网址")
        queued: list[_QueuedSeed] = []
        seen_urls: set[str] = set()
        for failure in failures:
            normalized_url = self._url_validator(str(failure["url"]))
            if normalized_url in seen_urls:
                continue
            seen_urls.add(normalized_url)
            source_id = (
                int(failure["source_id"])
                if failure["source_id"] is not None
                else None
            )
            source = None
            if source_id is not None:
                try:
                    source = self.repository.get_crawl_source(source_id)
                except KeyError:
                    source = None
            queued.append(
                _QueuedSeed(
                    source_id,
                    SeedSource(
                        normalized_url,
                        str(source["name"]) if source else "失败网址重试",
                        str(source["source_type"]) if source else "manual",
                    ),
                )
            )
        if not queued:
            raise ValueError("该次采集没有可重试的失败网址")
        return self._start_queued(queued, requested_by_user_id)

    def wait(self, run_id: int, timeout: float | None = None) -> None:
        worker = self._worker
        if worker is None or self._worker_run_id != run_id:
            return
        worker.join(timeout)
        if worker.is_alive():
            raise TimeoutError(f"crawl run {run_id} did not finish before timeout")

    def mark_stale_crawls_failed(self) -> int:
        return self.repository.mark_stale_crawls_failed()

    def _start_queued(
        self,
        queued: list[_QueuedSeed],
        requested_by_user_id: int,
    ) -> int:
        if not self._lock.acquire(blocking=False):
            raise CrawlAlreadyRunning("已有采集任务正在运行")
        try:
            try:
                run_id = self.repository.create_crawl_run(
                    requested_by_user_id,
                    [item.source_id for item in queued if item.source_id is not None],
                )
            except ActiveCrawlRunError as exc:
                raise CrawlAlreadyRunning("已有采集任务正在运行") from exc
            worker = Thread(
                target=self._run_worker,
                args=(run_id, queued),
                name=f"crawl-run-{run_id}",
                daemon=True,
            )
            self._worker = worker
            self._worker_run_id = run_id
            worker.start()
            return run_id
        except BaseException:
            self._lock.release()
            raise

    def _run_worker(self, run_id: int, queued: list[_QueuedSeed]) -> None:
        try:
            persisted_failure_count = 0
            try:
                result = _invoke_runner(
                    self._runner,
                    [item.seed for item in queued],
                    run_id,
                    lambda update: self._persist_progress(run_id, update),
                )
                counts, failures = _runner_result(result, queued)
            except Exception as exc:
                progress = self.repository.get_crawl_run(run_id)
                counts = (
                    int(progress["pages_seen"]),
                    int(progress["pages_saved"]),
                    int(progress["pages_skipped"]),
                )
                persisted_failure_count = int(progress["failures"])
                failures = [
                    {
                        "source_id": item.source_id,
                        "url": item.seed.url,
                        "error": str(exc),
                    }
                    for item in queued
                ]
            for failure in failures:
                self.repository.add_crawl_failure(
                    run_id,
                    failure["source_id"],
                    str(failure["url"]),
                    str(failure["error"]),
                )
            pages_seen, pages_saved, pages_skipped = counts
            failure_count = max(len(failures), persisted_failure_count)
            if failure_count == 0:
                status = "completed"
                message = "采集完成"
            elif pages_seen or pages_saved:
                status = "partial"
                message = "成功数据已保存，可在失败详情中单独重试。"
            else:
                status = "failed"
                message = str(failures[0]["error"])
            self.repository.finish_crawl_run(
                run_id,
                status,
                pages_seen,
                pages_saved,
                pages_skipped,
                failure_count,
                message,
            )
        finally:
            self._lock.release()

    def _production_runner(
        self,
        seeds: list[SeedSource],
        run_id: int,
        progress_callback: Callable[[Any], None],
    ) -> Any:
        del run_id
        return LeadAgent(repository=self.repository).run(
            "",
            seeds,
            progress_callback=progress_callback,
        )

    def _persist_progress(self, run_id: int, update: Any) -> None:
        self.repository.update_crawl_run_progress(
            run_id,
            _count_value(update, "pages_seen", "crawled_pages"),
            _count_value(
                update,
                "pages_saved",
                "companies_saved",
                "saved_companies",
            ),
            _count_value(update, "pages_skipped", "skipped_urls"),
            _count_value(update, "failures"),
            str(_result_value(update, "message", "") or ""),
        )


def _invoke_runner(
    runner: Callable[..., Any],
    seeds: list[SeedSource],
    run_id: int,
    progress_callback: Callable[[Any], None],
) -> Any:
    try:
        inspect.signature(runner).bind(seeds, run_id, progress_callback)
    except (TypeError, ValueError):
        return runner(seeds, run_id)
    return runner(seeds, run_id, progress_callback)


def _runner_result(
    result: Any,
    queued: list[_QueuedSeed],
) -> tuple[tuple[int, int, int], list[dict[str, Any]]]:
    if result is None:
        return (0, 0, 0), []
    pages_seen = _count_value(result, "pages_seen", "crawled_pages")
    pages_saved = _count_value(
        result,
        "pages_saved",
        "companies_saved",
        "saved_companies",
    )
    pages_skipped = _count_value(result, "pages_skipped", "skipped_urls")
    raw_failures = _result_value(result, "failures", 0)
    failure_items = raw_failures if isinstance(raw_failures, (list, tuple)) else []
    if not failure_items:
        messages = _result_value(result, "failure_messages", []) or []
        failure_items = list(messages)
    failures = [_failure_values(item, queued) for item in failure_items]
    declared_failure_count = (
        max(0, int(raw_failures))
        if not isinstance(raw_failures, (list, tuple))
        else len(raw_failures)
    )
    while len(failures) < declared_failure_count:
        fallback = queued[min(len(failures), len(queued) - 1)]
        failures.append(
            {
                "source_id": fallback.source_id,
                "url": fallback.seed.url,
                "error": "采集失败，未返回详细原因",
            }
        )
    return (pages_seen, pages_saved, pages_skipped), failures


def _failure_values(
    item: Any,
    queued: list[_QueuedSeed],
) -> dict[str, Any]:
    if isinstance(item, Mapping):
        url = str(item.get("url") or queued[0].seed.url)
        source_id = item.get("source_id")
        error = str(item.get("error") or "采集失败")
    else:
        text = str(item)
        possible_url, separator, possible_error = text.partition(": ")
        if separator and urlparse(possible_url).scheme in {"http", "https"}:
            url, error = possible_url, possible_error
        else:
            url, error = queued[0].seed.url, text
        source_id = None
    if source_id is None:
        source_id = _source_id_for_url(url, queued)
    return {"source_id": source_id, "url": url, "error": error}


def _source_id_for_url(url: str, queued: list[_QueuedSeed]) -> int | None:
    hostname = (urlparse(url).hostname or "").lower()
    for item in queued:
        seed_hostname = (urlparse(item.seed.url).hostname or "").lower()
        if hostname == seed_hostname or hostname.endswith(f".{seed_hostname}"):
            return item.source_id
    return queued[0].source_id if len(queued) == 1 else None


def _count_value(result: Any, *names: str) -> int:
    for name in names:
        value = _result_value(result, name, None)
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            return len(value)
        return max(0, int(value))
    return 0


def _result_value(result: Any, name: str, default: Any) -> Any:
    if isinstance(result, Mapping):
        return result.get(name, default)
    return getattr(result, name, default)


def _ordered_ids(values: Iterable[int]) -> list[int]:
    result: list[int] = []
    for value in values:
        parsed = int(value)
        if parsed not in result:
            result.append(parsed)
    return result
