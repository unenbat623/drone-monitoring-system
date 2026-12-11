"""Validate operator-recorded evidence. This module performs no physical operations."""

from datetime import datetime
import re

from observation.config import ConfigError, IDENTIFIER, read_json_config

FIELDS = {
    "controller": ("model", "revision"),
    "firmware": ("version", "toolchain"),
    "sensor": ("model", "interface_protocol"),
    "camera": ("model", "capture_api"),
    "sd_storage": ("module", "filesystem"),
    "motor_driver": ("model", "power_requirements"),
    "wiring": ("diagram_reference", "pin_assignments"),
    "electrical": ("voltage_limits", "current_limits"),
    "emergency_stop": ("circuit_reference", "observed_behavior"),
    "network": ("interface", "connectivity_test"),
    "notification_provider": ("provider", "delivery_test"),
}
EVIDENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def _timestamp(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
        return True
    except ValueError:
        return False


def validate_manifest(raw):
    if (
        not isinstance(raw, dict) or set(raw) != {"schema_version", "mode", "approval", "components"}
        or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
        or raw["mode"] not in ("UNVERIFIED", "PHYSICAL", "SIMULATION")
    ):
        raise ConfigError("invalid hardware manifest version, mode or fields")
    approval = raw["approval"]
    if approval is not None and (
        not isinstance(approval, dict) or set(approval) != {"operator_id", "bench_plan_id", "approved_at_utc"}
        or any(not isinstance(approval[key], str) or IDENTIFIER.fullmatch(approval[key]) is None
               for key in ("operator_id", "bench_plan_id"))
        or not _timestamp(approval["approved_at_utc"])
    ):
        raise ConfigError("invalid operator approval record")
    components = raw["components"]
    if not isinstance(components, dict) or components.keys() != FIELDS.keys():
        raise ConfigError("hardware manifest must enumerate each component")
    report = {}
    for name, fields in FIELDS.items():
        entry = components[name]
        if (
            not isinstance(entry, dict) or set(entry) != {"status", "facts", "evidence_id", "checked_at_utc"}
            or entry["status"] not in ("UNVERIFIED", "VERIFIED")
        ):
            raise ConfigError(f"invalid {name} status record")
        facts = entry["facts"]
        if (
            not isinstance(facts, dict) or facts.keys() != set(fields)
            or any(value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 2048)
                   for value in facts.values())
        ):
            raise ConfigError(f"invalid {name} component facts")
        evidence = entry["evidence_id"]
        if evidence is not None and (not isinstance(evidence, str) or EVIDENCE.fullmatch(evidence) is None):
            raise ConfigError(f"invalid {name} evidence reference")
        checked = entry["checked_at_utc"]
        if checked is not None and not _timestamp(checked):
            raise ConfigError(f"invalid {name} observation timestamp")
        if entry["status"] == "VERIFIED":
            if raw["mode"] != "PHYSICAL" or approval is None or any(value is None for value in facts.values()):
                raise ConfigError(f"{name} verification requires an approved physical bench and complete facts")
            if not evidence or not checked:
                raise ConfigError(f"{name} verification requires evidence and a timestamp")
            if datetime.fromisoformat(checked[:-1] + "+00:00") < datetime.fromisoformat(approval["approved_at_utc"][:-1] + "+00:00"):
                raise ConfigError(f"{name} check must follow operator approval")
        report[name] = entry["status"]
    return {
        "mode": raw["mode"], "physical_status": "OPERATOR_RECORDED" if all(value == "VERIFIED" for value in report.values())
        else "UNVERIFIED", "components": report,
    }


def inspect_manifest(path):
    return validate_manifest(read_json_config(path))
