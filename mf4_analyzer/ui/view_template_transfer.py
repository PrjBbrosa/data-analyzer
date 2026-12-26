"""Portable View template JSON. Import merges drafts, never writes settings."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from uuid import uuid4

from .view_template import CHANNELS_ONLY, ViewTemplate
from .view_template_store import (
    MAX_TEMPLATES, _object, parse_template, template_dict, validate_snapshot,
)

TRANSFER_FORMAT = "tracelab.view-templates"
TRANSFER_VERSION = 1
TRANSFER_SUFFIX = ".tracelab-template.json"
LEGACY_FORMAT = "tracelab.channel-configs"
LEGACY_SUFFIX = ".tracelab-config.json"
MAX_TRANSFER_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class ParsedTransfer:
    templates: tuple[ViewTemplate, ...]


@dataclass(frozen=True)
class ImportMergeResult:
    drafts: tuple[ViewTemplate, ...]
    imported_count: int
    replaced_count: int
    skipped_count: int


def _check_size(payload):
    if len(payload) > MAX_TRANSFER_BYTES:
        raise ValueError("模板文件不能超过 2 MiB")


def _invalid_number(value):
    raise ValueError(f"模板中的数值必须是有限数：{value}")


def _legacy_entry(entry):
    channels = entry.get("channels")
    if not isinstance(channels, list):
        raise ValueError("通道列表无效")
    return {
        "id": uuid4().hex, "name": entry.get("name"),
        "keep": asdict(CHANNELS_ONLY),
        "channels": [
            {"name": _object(row).get("name"), "unit": row.get("unit", "")}
            for row in channels
        ],
    }


def parse_transfer(payload: bytes | bytearray | str) -> ParsedTransfer:
    blob = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    _check_size(blob)
    try:
        raw = _object(json.loads(blob.decode("utf-8"), parse_constant=_invalid_number))
        if raw.get("format") not in (TRANSFER_FORMAT, LEGACY_FORMAT):
            raise ValueError("不是 TraceLab 模板或通道配置文件")
        if type(raw.get("version")) is not int or raw["version"] != TRANSFER_VERSION:
            raise ValueError("不支持的模板文件版本")
        legacy = raw["format"] == LEGACY_FORMAT
        items = raw.get("configs" if legacy else "templates")
        if not isinstance(items, list) or not 0 < len(items) <= MAX_TEMPLATES:
            raise ValueError(f"模板文件需包含 1 至 {MAX_TEMPLATES} 个模板")
        templates = tuple(
            parse_template(_legacy_entry(_object(item)) if legacy else _object(item), portable=True)
            for item in items
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, OverflowError) as exc:
        raise ValueError("模板文件不是有效的 UTF-8 JSON") from exc
    validate_snapshot(templates)
    return ParsedTransfer(templates)


def serialize_transfer(templates, *, exported_at=None) -> bytes:
    templates = list(templates)
    if not 0 < len(templates) <= MAX_TEMPLATES:
        raise ValueError(f"模板文件需包含 1 至 {MAX_TEMPLATES} 个模板")
    items = [parse_template(template_dict(t, portable=True), portable=True) for t in templates]
    validate_snapshot(items)
    payload = json.dumps({
        "format": TRANSFER_FORMAT, "version": TRANSFER_VERSION,
        "exported_at": exported_at or datetime.now(timezone.utc).isoformat(),
        "templates": [template_dict(t, portable=True) for t in items],
    }, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _check_size(payload)
    return payload


def _import_name(base, taken):
    index = 1
    while True:
        suffix = "（导入）" if index == 1 else f"（导入 {index}）"
        candidate = base + suffix
        if candidate.casefold() not in taken:
            return candidate
        index += 1


def merge_import(drafts, incoming, *, conflict_mode, id_factory) -> ImportMergeResult:
    if conflict_mode not in {"keep", "replace", "skip"}:
        raise ValueError("未知的同名处理方式")
    result = list(drafts)
    ids = {t.id for t in result}
    by_name = {t.name.casefold(): i for i, t in enumerate(result)}
    imported = replaced = skipped = 0
    for item in incoming:
        index = by_name.get(item.name.casefold())
        if index is not None and conflict_mode == "skip":
            skipped += 1
            continue
        if index is not None and conflict_mode == "replace":
            old = result[index]
            result[index] = replace(item, id=old.id, name=old.name,
                                    created_at=old.created_at, extra=old.extra)
            replaced += 1
            continue
        name = item.name if index is None else _import_name(item.name, by_name)
        key = item.id
        if key in ids:
            key = str(id_factory())
            if key in ids or not key:
                raise ValueError("导入时生成了重复的模板 ID")
        ids.add(key)
        by_name[name.casefold()] = len(result)
        result.append(replace(item, id=key, name=name))
        imported += 1
    validate_snapshot(result)
    return ImportMergeResult(tuple(result), imported, replaced, skipped)
