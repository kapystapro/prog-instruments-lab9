"""Concurrent image downloader for a CSV with a url column."""
import argparse
import asyncio
import csv
import logging
import math
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

LOG = logging.getLogger("images")
TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
         "image/webp": "webp"}
MAX_BYTES = 10 * 1024 * 1024


def read_urls(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or "url" not in reader.fieldnames:
            raise ValueError("В CSV нужен столбец url")
        return [(row["url"] or "").strip() for row in reader]


def save(path, data):
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


async def download(session, url, folder, index):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Ожидается URL HTTP или HTTPS")
    async with session.get(url) as response:
        response.raise_for_status()
        ext = TYPES.get(response.content_type)
        if not ext:
            raise ValueError(f"Недопустимый Content-Type {response.content_type}")
        data = bytearray()
        async for block in response.content.iter_chunked(65536):
            if len(data) + len(block) > MAX_BYTES:
                raise ValueError("Размер превышает 10 МиБ")
            data.extend(block)
        if not data:
            raise ValueError("Пустой ответ")
    target = folder / f"image_{index:05d}.{ext}"
    await asyncio.to_thread(save, target, data)
    return target.name


async def run(source, folder, limit=20, timeout=15):
    if not 1 <= limit <= 100 or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Лимит от 1 до 100, таймаут положительный")
    if source.resolve() == (folder / "report.csv").resolve():
        raise ValueError("CSV совпадает с файлом отчёта")
    urls = await asyncio.to_thread(read_urls, source)
    if not urls:
        raise ValueError("Нет адресов для загрузки")
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    jobs = iter(enumerate(urls, 1))
    results = [None] * len(urls)
    completed = 0

    async def worker(session):
        nonlocal completed
        # next() runs without await: each worker takes a distinct CSV row.
        for index, url in jobs:
            try:
                detail = await download(session, url, folder, index)
                status = "ok"
            except (aiohttp.ClientError, OSError, ValueError, asyncio.TimeoutError) as exc:
                status = "error"
                detail = f"{type(exc).__name__} {exc}".strip()
            results[index - 1] = (index, status, detail)
            completed += 1
            LOG.log(logging.INFO if status == "ok" else logging.WARNING,
                    "[%d/%d] №%d %s %s", completed, len(urls), index, status, detail)

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout),
        connector=aiohttp.TCPConnector(limit=limit),
        cookie_jar=aiohttp.DummyCookieJar(),
    ) as session:
        async with asyncio.TaskGroup() as group:
            for _ in range(min(limit, len(urls))):
                group.create_task(worker(session))
    await asyncio.to_thread(write_report, folder / "report.csv", results)
    success = sum(status == "ok" for _, status, _ in results)
    LOG.info("Всего %d, сохранено %d, ошибок %d", len(urls), success, len(urls)-success)
    return results


def write_report(path, results):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["index", "status", "detail"])
        writer.writerows(results)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--out", type=Path, default=Path("downloads"))
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=15)
    args = parser.parse_args()
    try:
        rows = asyncio.run(run(args.csv, args.out, args.limit, args.timeout))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    raise SystemExit(int(any(row[1] == "error" for row in rows)))
