"""Load and validate layered YAML settings with OmegaConf."""

import math
from dataclasses import dataclass, field
from pathlib import Path

from omegaconf import MISSING, DictConfig, OmegaConf
from yaml import YAMLError

CONFIG_DIR = Path(__file__).resolve().parent / "configs"
PROFILES = ("dev", "prod")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@dataclass
class PathsConfig:
    input: str = MISSING
    output: str = MISSING


@dataclass
class DownloadConfig:
    limit: int = MISSING
    timeout: float = MISSING


@dataclass
class LoggingConfig:
    level: str = MISSING


@dataclass
class AppConfig:
    environment: str = MISSING
    paths: PathsConfig = field(default_factory=PathsConfig)
    download: DownloadConfig = field(default_factory=DownloadConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)


def read_layer(path: Path) -> DictConfig:
    """Read one YAML mapping; reject lists instead of merging them."""
    try:
        layer = OmegaConf.load(path)
    except YAMLError as exc:
        raise ValueError(f"Некорректный YAML в {path}: {exc}") from exc
    if not isinstance(layer, DictConfig):
        raise ValueError(f"Конфиг {path} должен быть YAML-словарём")
    return layer


def load_config(
    profile: str = "dev",
    override_path: Path | None = None,
    cli_overrides: dict | None = None,
    config_dir: Path = CONFIG_DIR,
) -> AppConfig:
    """Priority: base < environment < optional YAML < explicit CLI."""
    if profile not in PROFILES:
        raise ValueError(f"Неизвестный профиль: {profile}")

    layers = [
        OmegaConf.structured(AppConfig),
        read_layer(config_dir / "base.yaml"),
        read_layer(config_dir / f"{profile}.yaml"),
    ]
    if override_path is not None:
        layers.append(read_layer(override_path))
    if cli_overrides:
        layers.append(OmegaConf.create(cli_overrides))

    merged = OmegaConf.merge(*layers)
    config = OmegaConf.to_object(merged)
    validate(config, profile)
    return config


def validate(config: AppConfig, profile: str) -> None:
    """Check semantic constraints after resolving interpolations."""
    if config.environment != profile:
        raise ValueError("environment должен совпадать с выбранным профилем")
    if not config.paths.input.strip() or not config.paths.output.strip():
        raise ValueError("Пути к CSV и каталогу не могут быть пустыми")
    if not 1 <= config.download.limit <= 100:
        raise ValueError("download.limit должен быть от 1 до 100")
    timeout = config.download.timeout
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("download.timeout должен быть положительным")
    if config.logging.level not in LOG_LEVELS:
        raise ValueError("Недопустимый logging.level")


def config_as_yaml(config: AppConfig) -> str:
    """Show effective configuration without starting the downloader."""
    return OmegaConf.to_yaml(OmegaConf.structured(config), resolve=True)
