import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo import png, server
from main import run


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "input.csv"
        self.out = Path(tmp.name) / "out"

    async def batch(self, base, *keys, **kwargs):
        self.source.write_text(
            "url\n" + "".join(f"{base}/{k}\n" for k in keys)
        )
        return await run(self.source, self.out, **kwargs)

    async def test_parallelism_and_order(self):
        async with server() as (base, stats):
            rows = await self.batch(base, "1", "2", "3", "1", limit=2)
            self.assertEqual(stats["peak"], 2)
            for (i, status, name), n in zip(rows, [1, 2, 3, 1], strict=True):
                self.assertEqual(status, "ok")
                self.assertEqual((self.out / name).read_bytes(), png(n))
            with (self.out / "report.csv").open(encoding="utf-8-sig") as file:
                indices = [r["index"] for r in csv.DictReader(file)]
                self.assertEqual(indices, list("1234"))

    async def test_errors_do_not_stop_queue(self):
        async with server() as (base, stats):
            rows = await self.batch(
                base, "missing", "text", "empty", "1", limit=1
            )
            self.assertEqual(stats["peak"], 1)
            self.assertEqual([r[1] for r in rows], ["error"] * 3 + ["ok"])
            self.assertIn("404", rows[0][2])

    async def test_timeout(self):
        async with server() as (base, _):
            rows = await self.batch(base, "slow", timeout=0.1)
            self.assertIn("Timeout", rows[0][2])

    async def test_size_cap(self):
        with patch("main.MAX_BYTES", 10):
            async with server() as (base, _):
                rows = await self.batch(base, "1")
                self.assertEqual(rows[0][1], "error")
                self.assertEqual(list(self.out.glob("*.png")), [])

    async def test_bad_url(self):
        self.source.write_text("url\nwrong\n")
        rows = await run(self.source, self.out)
        self.assertEqual(rows[0][1], "error")

    async def test_bad_csv(self):
        for text in ("", "url\n", "link\nwrong\n"):
            self.source.write_text(text)
            with self.assertRaises(ValueError):
                await run(self.source, self.out)

    async def test_bad_limits(self):
        for limit in (0, -1, 101):
            with self.assertRaises(ValueError):
                await run(self.source, self.out, limit)

    async def test_report_collision(self):
        with self.assertRaises(ValueError):
            await run(self.out / "report.csv", self.out)
