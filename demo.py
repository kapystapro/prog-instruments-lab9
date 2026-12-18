"""Local HTTP demonstration with deterministic PNG responses."""
import asyncio
import logging
import struct
import zlib
from contextlib import asynccontextmanager
from pathlib import Path

from aiohttp import web

from main import run


def png(n):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(
            ">I", zlib.crc32(tag + data))
    header = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    line = bytes((n * 31 % 256, 150, 255 - n * 19 % 256)) * 64
    pixels = (b"\0" + line) * 64
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


@asynccontextmanager
async def server():
    stats = {"active": 0, "peak": 0}

    async def handle(request):
        key = request.match_info["key"]
        stats["active"] += 1
        stats["peak"] = max(stats["peak"], stats["active"])
        try:
            await asyncio.sleep(0.3 if key == "slow" else 0.04)
            if key == "missing":
                raise web.HTTPNotFound()
            if key == "text":
                return web.Response(text="not an image")
            number = int(key) if key.isdigit() else 0
            body = b"" if key == "empty" else png(number)
            return web.Response(body=body, content_type="image/png")
        finally:
            stats["active"] -= 1

    app = web.Application()
    app.router.add_get("/{key}", handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        yield f"http://127.0.0.1:{runner.addresses[0][1]}", stats
    finally:
        await runner.cleanup()


async def demo():
    async with server() as (base, stats):
        source = Path("demo_urls.csv")
        keys = ["1", "2", "3", "missing", "4", "text", "5", "6"]
        source.write_text("url\n" + "".join(f"{base}/{k}\n" for k in keys))
        rows = await run(source, Path("downloads/demo"), limit=3)
        print("Пик одновременных запросов", stats["peak"])
        assert stats["peak"] == 3
        assert [i for i, status, _ in rows if status == "error"] == [4, 6]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(demo())
