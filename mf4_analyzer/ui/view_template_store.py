"""Versioned, rollback-safe local storage for time View templates."""
from __future__ import annotations

import json
import math
from dataclasses import asdict, replace
from datetime import datetime, timezone
from uuid import uuid4

from .view_state import _coerce_pair, normalize_time_filter
from .view_template import (
    CHANNELS_ONLY, KeepFlags, TemplateChannel, TemplateLayout, TemplateXAxis, ViewTemplate, has_ranges,
)

# These bounds apply only to portable files. Existing local records may be
# longer or more numerous, including after a user edits the migrated library.
MAX_TEMPLATES = 100
MAX_CHANNELS = 2_000
MAX_NAME = 80
MAX_CHANNEL_NAME = 180
MAX_UNIT = 32


class _UnsupportedVersion(ValueError):
    pass


def _text(value, *, blank=False, limit=None, field="名称"):
    if not isinstance(value, str) or not (blank or value.strip()):
        raise ValueError(f"{field}无效")
    if limit is not None and len(value) > limit:
        raise ValueError(f"{field}最长 {limit} 个字符")
    return value


def _sequence(values):
    if not isinstance(values, (list, tuple)):
        raise ValueError("模板列表格式不正确")
    return values


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("模板记录格式不正确")
    return value


def _channel_fields(row, field, portable, *, time_axis=False):
    name = _text(row.get("name", ""), blank=time_axis, field=f"{field}名")
    channel = f"{field}“{name}”"
    if portable and len(name) > MAX_CHANNEL_NAME:
        raise ValueError(f"{channel}的通道名最长 {MAX_CHANNEL_NAME} 个字符")
    also = tuple(
        _text(n, limit=MAX_CHANNEL_NAME if portable else None, field=f"{channel}的别名")
        for n in _sequence(row.get("also", ()))
    )
    unit = _text(row.get("unit", ""), blank=True, limit=MAX_UNIT if portable else None,
                 field=f"{channel}的单位")
    return name, also, unit


def _number(value):
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("模板中的数值必须是有限数")
    return value


def _filter(value):
    if value is None:
        return None
    spec = _object(_object(value).get("spec"))
    for key in ("enabled", "show_original", "show_filtered"):
        if type(value.get(key)) is not bool:
            raise ValueError("滤波开关无效")
    kind = spec.get("kind")
    if kind not in ("low", "high", "band", "bandstop"):
        raise ValueError("滤波类型无效")
    if _number(spec.get("order")) not in (2, 4, 6, 8):
        raise ValueError("滤波阶数无效")
    for key in ("cutoff", "cutoff_lo", "cutoff_hi"):
        if key in spec and not 0 <= _number(spec[key]) <= 1e6:
            raise ValueError("滤波频率超出范围")
    if not value["enabled"]:
        return normalize_time_filter(value)
    if kind in ("band", "bandstop"):
        if not 0 < _number(spec.get("cutoff_lo")) < _number(spec.get("cutoff_hi")):
            raise ValueError("请检查滤波频率上下限")
    elif _number(spec.get("cutoff")) <= 0:
        raise ValueError("滤波频率必须为正数")
    return normalize_time_filter(value)


def _channels(values, portable):
    rows = []
    owners = {}
    if not _sequence(values):
        raise ValueError("每个模板至少需要一个通道")
    if portable and len(values) > MAX_CHANNELS:
        raise ValueError(f"每个模板最多可传输 {MAX_CHANNELS} 个通道")
    for index, raw in enumerate(values, 1):
        name, also, unit = _channel_fields(_object(raw), f"第 {index} 行通道", portable)
        for candidate in (name, *also):
            if candidate in owners:
                raise ValueError(f"第 {owners[candidate]} 行和第 {index} 行的名称重复：{candidate}")
            owners[candidate] = index
        limits = raw.get("y")
        if limits is not None:
            limits = _coerce_pair(tuple(_number(n) for n in _sequence(limits)))
            if limits is None:
                raise ValueError(f"第 {index} 行的纵轴范围无效")
        auto = raw.get("y_auto", False)
        if type(auto) is not bool:
            raise ValueError(f"第 {index} 行的自动纵轴标记无效")
        # An older version may record a range beside a flag it doesn't know.
        rows.append(TemplateChannel(name, unit, also, limits, auto and limits is None))
    return tuple(rows)


def _layout(raw, channels):
    if raw is None:
        return None
    mode = _object(raw).get("plot_mode")
    if mode not in ("subplot", "overlay"):
        raise ValueError("排布无效")
    groups = []
    available = {row.name for row in channels}
    for members in _sequence(raw.get("axis_groups", ())):
        if not _sequence(members):
            raise ValueError("共轴组不能为空")
        for name in members:
            if _text(name) not in available:
                raise ValueError("共轴组内存在重复或未知通道")
            available.remove(name)
        groups.append(tuple(members))
    return TemplateLayout(mode, tuple(groups))


def _x_axis(raw, portable):
    if raw is None:
        return None
    mode = _object(raw).get("mode")
    if mode not in ("time", "channel"):
        raise ValueError("横坐标类型无效")
    name, also, unit = _channel_fields(raw, "横坐标通道", portable, time_axis=mode == "time")
    if (mode == "time" and (name or also)) or len(set((name, *also))) != 1 + len(also):
        raise ValueError("横坐标通道名称无效或重复")
    label = raw.get("label")
    if label is not None:
        _text(label, blank=True, limit=512 if portable else None, field=f"横坐标“{name}”的标题")
    return TemplateXAxis(mode, name, also, unit, label)


def template_dict(template, *, portable=False):
    """Reattach local extensions by field path and raw channel, never by row index."""
    if not isinstance(template, ViewTemplate):
        raise ValueError("模板类型无效")
    raw = asdict(template)
    extra = raw.pop("extra")
    for row in raw["channels"]:
        # Written only when used, so other templates keep their exact bytes.
        if not row["y_auto"]:
            del row["y_auto"]
    if extra and not portable:
        for location, value in _locations(raw):
            if location in extra:
                value.update(extra[location])
    return raw


def _locations(raw):
    yield (), raw
    for key in ("x", "filter", "layout", "keep"):
        if raw.get(key) is not None:
            yield (key,), raw[key]
    if isinstance(raw.get("filter"), dict) and isinstance(raw["filter"].get("spec"), dict):
        yield ("filter", "spec"), raw["filter"]["spec"]
    for row in raw["channels"]:
        yield ("channels", row["name"]), row


def parse_template(raw, *, portable=False):
    if any(type(raw.get(k, 1)) is not int or raw.get(k, 1) != 1
           for k in ("version", "schema_version")):
        raise _UnsupportedVersion("模板版本不受支持")
    flags = _object(raw.get("keep"))
    keys = ("x", "filter", "layout", "y")
    if not all(type(flags.get(k)) is bool for k in keys):
        raise ValueError("模板开关无效")
    keep = KeepFlags(*(flags[key] for key in keys))
    rows = _channels(raw.get("channels"), portable)
    x = _x_axis(raw.get("x"), portable)
    filt = _filter(raw.get("filter"))
    layout = _layout(raw.get("layout"), rows)
    if (keep.x and not x or keep.filter and not filt or keep.layout and not layout
            or keep.y and not has_ranges(rows)):
        raise ValueError("开启的项目必须有内容")
    metadata_limit = 128 if portable else None
    result = ViewTemplate(
        _text(raw.get("id"), limit=metadata_limit, field="模板 ID"),
        _text(raw.get("name"), limit=MAX_NAME if portable else None, field="模板名称").strip(),
        rows, keep, x, filt, layout,
        _text(raw.get("created_at", ""), limit=metadata_limit, blank=True, field="创建时间"),
        _text(raw.get("updated_at", ""), limit=metadata_limit, blank=True, field="更新时间"),
    )
    if portable:
        return result
    known = dict(_locations(template_dict(result, portable=True)))
    extra = {}
    for path, obj in _locations(raw):
        unknown = obj.keys() - known[path].keys()
        if path[:1] == ("channels",):
            unknown.discard("y_auto")
        if unknown:
            extra[path] = {key: obj[key] for key in unknown}
    return replace(result, extra=extra)


def _legacy(entry):
    raw = dict(entry)
    version = raw.pop("schema_version")
    if isinstance(version, str):
        version = int(version)
    if type(version) is not int:
        raise ValueError("通道配置版本格式损坏")
    if version not in (1, 2):
        raise _UnsupportedVersion("不支持的通道配置版本")
    names = _sequence(raw.pop("channel_names"))
    hints = raw.pop("channel_unit_hints", {})
    hints = _object(hints) if version == 2 else {}
    _text(raw["created_at"])
    _text(raw["updated_at"])
    raw["id"] = raw.pop("config_id")
    raw["channels"] = [dict(name=n, unit=hints.get(n, "")) for n in dict.fromkeys(names)]
    raw["keep"] = asdict(CHANNELS_ONLY)
    return parse_template(raw)


def validate_snapshot(templates):
    if len({t.id for t in templates}) != len(templates):
        raise ValueError("模板 ID 重复")
    if len({t.name.casefold() for t in templates}) != len(templates):
        raise ValueError("模板名称重复")


def merge_snapshot(base, mine, theirs):
    """Combine two edits of one library. Each argument is (templates, default_id).

    Another TraceLab window may save while this one holds a draft. A template
    edited here wins, everything else follows what was saved there.
    """
    old, edited, other = ({t.id: t for t in rows} for rows, _ in (base, mine, theirs))
    rows = []
    for key in dict.fromkeys((*edited, *other)):
        source = other if edited.get(key) == old.get(key) else edited
        if key in source:
            rows.append(source[key])
    names = set()
    for template in rows:
        if template.name.casefold() in names:
            raise ValueError(f"另一个窗口已保存同名模板“{template.name}”，请改名后再保存")
        names.add(template.name.casefold())
    return rows, theirs[1] if mine[1] == base[1] else mine[1]


class ViewTemplateStore:
    SETTINGS_KEY = "view_template/templates_v1"
    LEGACY_KEY = "channel_selection/configs_v1"

    def __init__(self, settings, *, now=None, id_factory=None):
        self._settings = settings
        self._now = now or (lambda: datetime.now(timezone.utc).isoformat())
        self._id_factory = id_factory or (lambda: uuid4().hex)
        self._load()
        self._reserved = {t.id for t in self._templates}

    def list(self):
        return list(self._templates)

    def get(self, template_id):
        return next((t for t in self._templates if t.id == template_id), None)

    def new_draft_id(self):
        while True:
            key = str(self._id_factory())
            if key and key not in self._reserved:
                self._reserved.add(key)
                return key

    def _stored(self):
        settings = self._settings
        return settings.value(self.SETTINGS_KEY) if settings.contains(self.SETTINGS_KEY) else None

    def reload(self):
        """Take over what another TraceLab window saved. Return whether it changed.

        Every write replaces the whole library, so writing from a stale copy
        would silently drop templates saved elsewhere.
        """
        self._settings.sync()
        if self._stored() == self._raw:
            return False
        known = self._templates, self._opaque, self._extra, self.default_id
        self._load()
        if self.read_only_reason:
            self._templates, self._opaque, self._extra, self.default_id = known
        self._reserved.update(t.id for t in self._templates)
        return True

    def _load(self):
        self._templates = []
        self._opaque = []
        self._extra = {}
        self.default_id = None
        self.read_only_reason = ""
        self.load_warning = ""
        self._raw = self._stored()
        legacy = self._raw is None
        try:
            if legacy:
                entries = _sequence(json.loads(self._settings.value(self.LEGACY_KEY, "[]")))
            else:
                raw = _object(json.loads(self._raw))
                if type(raw.get("version")) is not int or raw["version"] != 1:
                    raise ValueError("版本不受支持")
                entries = _sequence(raw.pop("templates", None))
                self.default_id = raw.pop("default_id", None)
                self._extra = raw
        except (TypeError, ValueError, RecursionError):
            self.read_only_reason = "模板库格式损坏或版本不受支持，本次只读"
            return
        ids, names = set(), set()
        reasons = {"格式损坏": 0, "版本不受支持": 0, "名称或 ID 重复": 0}
        for entry in entries:
            try:
                _object(entry)
                # A previous migration copied over-limit records verbatim into
                # the new array. Never reinterpret a damaged/future template as
                # legacy just because some extension resembles an old key.
                old_shape = ("config_id" in entry and "channel_names" in entry
                             and not {"version", "id", "channels", "keep"}.intersection(entry))
                template = _legacy(entry) if legacy or old_shape else parse_template(entry)
            except _UnsupportedVersion:
                reason = "版本不受支持"
            except (ValueError, KeyError, TypeError, OverflowError):
                reason = "格式损坏"
            else:
                folded = template.name.casefold()
                if template.id not in ids and folded not in names:
                    self._templates.append(template)
                    ids.add(template.id)
                    names.add(folded)
                    continue
                reason = "名称或 ID 重复"
            self._opaque.append(entry)
            reasons[reason] += 1
        if self._opaque:
            detail = "、".join(f"{reason} {n} 条" for reason, n in reasons.items() if n)
            self.load_warning = f"有 {len(self._opaque)} 条记录未显示（{detail}），原始记录已保留。"
        if not self.get(self.default_id):
            self.default_id = None

    def commit_snapshot(self, templates, default_id):
        if self.read_only_reason:
            raise ValueError(self.read_only_reason)
        validated = [parse_template(template_dict(t)) for t in templates]
        validate_snapshot(validated)
        timestamp = str(self._now())
        updated = []
        existing = {t.id: t for t in self._templates}
        for t in validated:
            old = existing.get(t.id)
            if old:
                t = replace(t, created_at=old.created_at, updated_at=old.updated_at,
                            extra={**old.extra, **t.extra})
                if old != t:
                    t = replace(t, updated_at=timestamp)
            else:
                t = replace(t, created_at=timestamp, updated_at=timestamp)
            updated.append(t)
        if default_id not in {t.id for t in updated}:
            default_id = None
        payload = json.dumps({
            **self._extra, "version": 1, "default_id": default_id,
            "templates": [template_dict(t) for t in updated] + self._opaque,
        }, ensure_ascii=False, separators=(",", ":"))
        self._write(payload)
        self._raw = payload
        self._templates = updated
        self.default_id = default_id
        self._reserved.update(t.id for t in updated)
        return self.list()

    def _write(self, payload):
        settings = self._settings
        existed = settings.contains(self.SETTINGS_KEY)
        previous = settings.value(self.SETTINGS_KEY)
        try:
            settings.setValue(self.SETTINGS_KEY, payload)
            settings.sync()
            if int(settings.status()):
                raise OSError(f"设置同步失败（{int(settings.status())}）")
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            try:
                if existed:
                    settings.setValue(self.SETTINGS_KEY, previous)
                else:
                    settings.remove(self.SETTINGS_KEY)
                settings.sync()
            except (OSError, RuntimeError, TypeError, ValueError) as rollback:
                raise OSError(f"模板写入失败，恢复设置失败：{rollback}") from exc
            raise OSError(f"模板写入失败：{exc}") from exc
