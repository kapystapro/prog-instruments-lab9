"""Tests for YAML layering, validation and application integration."""

import asyncio
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from omegaconf import OmegaConf
from omegaconf.errors import OmegaConfBaseException

from config_loader import CONFIG_DIR, load_config
from demo import server

MAIN = Path(__file__).resolve().with_name("main.py")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.override = self.directory / "override.yaml"

    def write_override(self, text):
        self.override.write_text(text, encoding="utf-8")
        return self.override

    def test_dev(self):
        cfg = load_config()
        self.assertEqual(cfg.environment, "dev")
        self.assertEqual(cfg.paths.input, "images.csv")
        self.assertEqual(cfg.paths.output, "downloads/dev")
        self.assertEqual(cfg.download.limit, 3)
        self.assertEqual(cfg.download.timeout, 5)
        self.assertEqual(cfg.logging.level, "DEBUG")

    def test_prod_inheritance(self):
        cfg = load_config("prod")
        self.assertEqual(cfg.paths.output, "downloads/prod")
        self.assertEqual(cfg.download.limit, 20)
        self.assertEqual(cfg.download.timeout, 30)
        self.assertEqual(cfg.logging.level, "INFO")

    def test_optional_layer(self):
        path = self.write_override("download:\n  limit: 7\n")
        cfg = load_config("prod", path)
        self.assertEqual(cfg.download.limit, 7)
        self.assertEqual(cfg.download.timeout, 30)

    def test_cli_wins(self):
        path = self.write_override("download:\n  limit: 7\n")
        cfg = load_config("dev", path, {"download": {"limit": 4}})
        self.assertEqual(cfg.download.limit, 4)
        self.assertEqual(cfg.logging.level, "DEBUG")

    def test_unknown_key(self):
        path = self.write_override("download:\n  limitt: 8\n")
        with self.assertRaises(OmegaConfBaseException):
            load_config("dev", path)

    def test_wrong_type(self):
        path = self.write_override("download:\n  limit: many\n")
        with self.assertRaises(OmegaConfBaseException):
            load_config("dev", path)

    def test_invalid_values(self):
        for text in (
            "download:\n  limit: 0\n",
            "download:\n  limit: 101\n",
            "download:\n  timeout: -1\n",
            "download:\n  timeout: .nan\n",
            "logging:\n  level: TRACE\n",
            "paths:\n  input: ''\n",
            "environment: prod\n",
        ):
            with self.subTest(text=text):
                path = self.write_override(text)
                with self.assertRaises(ValueError):
                    load_config("dev", path)

    def test_missing_required_key(self):
        cfgdir = self.directory / "configs"
        shutil.copytree(CONFIG_DIR, cfgdir)
        (cfgdir / "base.yaml").write_text(
            "download: {}\npaths: {}\nlogging: {}\n",
            encoding="utf-8",
        )
        with self.assertRaises(OmegaConfBaseException):
            load_config(config_dir=cfgdir)

    def test_bad_yaml(self):
        path = self.write_override("download: [1,\n")
        with self.assertRaises(ValueError):
            load_config("dev", path)

    def test_nonmapping_yaml(self):
        path = self.write_override("- dev\n- prod\n")
        with self.assertRaises(ValueError):
            load_config("dev", path)

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            load_config("prod", self.override)

    def test_cli_show_effective_yaml(self):
        path = self.write_override("download:\n  limit: 7\n")
        result = subprocess.run(
            [
                sys.executable, str(MAIN), "--profile", "prod",
                "--config", str(path), "--limit", "4", "--show-config",
            ],
            capture_output=True, text=True, check=True,
        )
        cfg = OmegaConf.create(result.stdout)
        self.assertEqual(cfg.download.limit, 4)
        self.assertEqual(cfg.download.timeout, 30)
        self.assertEqual(cfg.paths.output, "downloads/prod")

    def test_cli_invalid_config_exits_cleanly(self):
        path = self.write_override("download: [1,\n")
        result = subprocess.run(
            [sys.executable, str(MAIN), "--config", str(path)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)


class ConfigIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_downloader_uses_yaml_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            source = directory / "input.csv"
            output = directory / "result"
            override = directory / "settings.yaml"
            async with server() as (base, stats):
                source.write_text(
                    "url\n" + "".join(
                        f"{base}/{i}\n" for i in range(1, 5)
                    ),
                    encoding="utf-8",
                )
                override.write_text(
                    OmegaConf.to_yaml(OmegaConf.create({
                        "paths": {
                            "input": str(source),
                            "output": str(output),
                        },
                        "download": {"limit": 2},
                    })),
                    encoding="utf-8",
                )
                process = await asyncio.create_subprocess_exec(
                    sys.executable, str(MAIN),
                    "--profile", "prod", "--config", str(override),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=10,
                )
                self.assertEqual(process.returncode, 0, stderr.decode())
                self.assertEqual(stats["peak"], 2)
                self.assertEqual(len(list(output.glob("*.png"))), 4)
                self.assertTrue((output / "report.csv").is_file())
