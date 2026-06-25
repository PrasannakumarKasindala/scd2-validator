"""The validation contract.

An SCD2 table's column names and its "open" convention (how the current row's
``valid_to`` is encoded) vary by shop. Rather than hardcode them, the contract
maps them explicitly. This is the same instinct as a data contract: the rules
live in a reviewable file, not scattered through code (see ADR-002).

The contract is a plain dict so it stays dependency-free; YAML parsing is the
only place ``pyyaml`` is touched, and it degrades to a tiny built-in parser if
PyYAML is absent so the core needs no third-party deps.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Severities. Errors fail the run (non-zero exit); warnings are reported only.
ERROR = "error"
WARN = "warn"
OFF = "off"

DEFAULT_CHECKS: dict[str, str] = {
    "invalid_interval": ERROR,          # valid_from >= valid_to
    "overlaps": ERROR,                  # two versions cover the same instant
    "multiple_current": ERROR,          # more than one open row per key
    "current_flag_consistency": ERROR,  # is_current disagrees with valid_to
    "surrogate_uniqueness": ERROR,      # surrogate key repeats
    "duplicate_versions": ERROR,        # same (key, valid_from) twice
    "gaps": WARN,                       # a version boundary leaves a hole
}


@dataclass
class Contract:
    natural_key: list[str]
    valid_from: str
    valid_to: str
    surrogate_key: str | None = None
    current_flag: str | None = None
    # How the current (open) row encodes valid_to. Either the literal string
    # "NULL", or a sentinel value such as "9999-12-31".
    open_sentinel: str = "NULL"
    checks: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_CHECKS))

    def enabled(self) -> dict[str, str]:
        return {k: v for k, v in self.checks.items() if v != OFF}

    def validate(self) -> None:
        if not self.natural_key:
            raise ValueError("contract.natural_key must list at least one column")
        if self.checks.get("current_flag_consistency") != OFF and not self.current_flag:
            # Can't check a flag we weren't told about; downgrade rather than crash.
            self.checks["current_flag_consistency"] = OFF
        if self.checks.get("surrogate_uniqueness") != OFF and not self.surrogate_key:
            self.checks["surrogate_uniqueness"] = OFF
        for name, sev in self.checks.items():
            if name not in DEFAULT_CHECKS:
                raise ValueError(
                    f"unknown check '{name}'; valid checks: "
                    + ", ".join(sorted(DEFAULT_CHECKS))
                )
            if sev not in (ERROR, WARN, OFF):
                raise ValueError(f"check '{name}' has invalid severity '{sev}'")


def _norm_sev(v: object) -> str:
    """Map YAML/plain-text severity values to ERROR/WARN/OFF.

    YAML 1.1 turns a bare ``off`` into the boolean ``False`` (and ``on`` into
    ``True``), so a contract line ``gaps: off`` arrives here as ``False``. We
    absorb that and the usual synonyms rather than surprising the user.
    """
    if isinstance(v, bool):
        return OFF if v is False else ERROR
    s = str(v).strip().lower()
    if s in ("off", "false", "no", "none", "disabled"):
        return OFF
    if s in ("warn", "warning"):
        return WARN
    if s in ("error", "err", "fail"):
        return ERROR
    return s  # let validate() reject anything genuinely unknown


def from_dict(d: dict) -> Contract:
    nk = d.get("natural_key")
    if isinstance(nk, str):
        nk = [nk]
    checks = dict(DEFAULT_CHECKS)
    for name, sev in (d.get("checks") or {}).items():
        checks[name] = _norm_sev(sev)
    c = Contract(
        natural_key=list(nk or []),
        valid_from=d["valid_from"],
        valid_to=d["valid_to"],
        surrogate_key=d.get("surrogate_key"),
        current_flag=d.get("current_flag"),
        open_sentinel=str(d.get("open_sentinel", "NULL")),
        checks=checks,
    )
    c.validate()
    return c


def load(path: str) -> Contract:
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        import yaml  # optional; nicer errors, multi-doc, etc.
        data = yaml.safe_load(text)
    except ImportError:
        data = _mini_yaml(text)
    return from_dict(data)


def _mini_yaml(text: str) -> dict:
    """A deliberately tiny YAML subset parser for the flat contract shape.

    Handles ``key: value``, ``key: [a, b]`` inline lists, and a nested
    ``checks:`` block of ``name: severity``. Not a general YAML parser -- it
    exists only so the core has zero required dependencies.
    """
    out: dict = {}
    section: str | None = None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indented = raw[0] in " \t"
        key, _, val = raw.strip().partition(":")
        key, val = key.strip(), val.strip().strip("'\"")
        if indented and section:
            out[section][key] = val
            continue
        if val == "":
            section = key
            out[section] = {}
        elif val.startswith("[") and val.endswith("]"):
            out[key] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
            section = None
        else:
            out[key] = val
            section = None
    return out
