"""Read and validate config.toml."""

import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

BREAK_TYPES = (
    "missing_in_statement",
    "missing_in_book",
    "duplicate_in_statement",
    "duplicate_in_book",
    "price",
    "quantity",
    "currency",
    "settlement_date",
    "identifier_wrong",
    "identifier_format",
)


class ConfigError(ValueError):
    """The configuration file is missing a value or holds an impossible one."""


@dataclass(frozen=True)
class DataConfig:
    """Parameters of the synthetic data generator."""

    seed: int
    report_date: date
    business_days: int
    trades_per_day: int
    instruments: int
    reference_coverage: float
    split_rate: float
    repeat_rate: float
    rounding_rate: float
    error_rates: dict[str, float]

    def __post_init__(self) -> None:
        if self.report_date.isoweekday() > 5:
            raise ConfigError("data.report_date must be a weekday")
        for name in ("business_days", "trades_per_day", "instruments"):
            if getattr(self, name) < 1:
                raise ConfigError(f"data.{name} must be at least 1")
        if set(self.error_rates) != set(BREAK_TYPES):
            raise ConfigError(f"data.error_rates must list exactly: {', '.join(BREAK_TYPES)}")
        shares = {
            "reference_coverage": self.reference_coverage,
            "split_rate": self.split_rate,
            "repeat_rate": self.repeat_rate,
            "rounding_rate": self.rounding_rate,
            **self.error_rates,
        }
        for name, value in shares.items():
            if not 0 <= value <= 1:
                raise ConfigError(f"data: {name} must be between 0 and 1, got {value}")


@dataclass(frozen=True)
class MatchingConfig:
    """Tolerances used by the matching rules."""

    price_tolerance_abs: float
    price_tolerance_bps: float
    max_fills: int

    def __post_init__(self) -> None:
        if self.price_tolerance_abs < 0 or self.price_tolerance_bps < 0:
            raise ConfigError("matching: tolerances cannot be negative")
        if self.max_fills < 2:
            raise ConfigError("matching: max_fills must be at least 2")


@dataclass(frozen=True)
class SeverityConfig:
    """Limits used to rank the breaks."""

    high_amount: float
    medium_amount: float
    old_after_days: int

    def __post_init__(self) -> None:
        if not 0 <= self.medium_amount <= self.high_amount:
            raise ConfigError("severity: medium_amount must be between 0 and high_amount")


@dataclass(frozen=True)
class Config:
    """The whole configuration."""

    data: DataConfig
    matching: MatchingConfig
    severity: SeverityConfig
    fx_to_eur: dict[str, float]

    def __post_init__(self) -> None:
        if len(self.fx_to_eur) < 2 or min(self.fx_to_eur.values()) <= 0:
            raise ConfigError("fx_to_eur needs at least two currencies with positive rates")


def load_config(path: Path) -> Config:
    """Load the TOML file and check every value."""
    if not path.is_file():
        raise ConfigError(f"configuration file not found: {path}")
    try:
        raw: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} is not a valid TOML file: {error}") from error
    try:
        return Config(
            data=DataConfig(**raw["data"]),
            matching=MatchingConfig(**raw["matching"]),
            severity=SeverityConfig(**raw["severity"]),
            fx_to_eur=raw["fx_to_eur"],
        )
    except KeyError as error:
        raise ConfigError(f"missing section in {path}: {error}") from error
    except TypeError as error:
        raise ConfigError(f"unknown or missing parameter in {path}: {error}") from error
