"""Reproducible DBC selection for one CAN source."""

from dataclasses import dataclass
import hashlib
import json
from numbers import Integral
import os
import re


def valid_dbc_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def normalize_excluded_keys(keys):
    from .dbc_set import frame_key, key_id, key_is_extended

    normalized = set()
    for key in keys:
        if (not isinstance(key, Integral) or isinstance(key, bool)
                or key != frame_key(key_id(key), key_is_extended(key))):
            raise ValueError(f"无效的 CAN 排除帧键：{key!r}")
        normalized.add(int(key))
    return tuple(sorted(normalized))


@dataclass(frozen=True)
class DbcMember:
    path: str
    sha256: str | None = None

    def __post_init__(self):
        if not isinstance(self.path, str) or not self.path or "\x00" in self.path:
            raise ValueError("无效的 DBC 文件路径")
        if self.sha256 is not None and not valid_dbc_sha256(self.sha256):
            raise ValueError(f"无效的 DBC 内容摘要：{self.path}")


@dataclass(frozen=True)
class CanDecodeBinding:
    members: tuple[DbcMember, ...]
    excluded_keys: tuple[int, ...] = ()

    def __post_init__(self):
        members = tuple(self.members)
        if not members or any(not isinstance(member, DbcMember) for member in members):
            raise ValueError("DBC 解码配置必须包含有效的 DBC 文件")
        object.__setattr__(self, "members", members)
        object.__setattr__(self, "excluded_keys", normalize_excluded_keys(self.excluded_keys))

    @classmethod
    def from_paths(cls, paths, excluded_keys=(), *, sha256s=None):
        paths = tuple(os.fspath(path) for path in paths)
        hashes = (None,) * len(paths) if sha256s is None else tuple(sha256s)
        if len(hashes) != len(paths):
            raise ValueError("DBC 文件与内容摘要数量不一致")
        return cls(tuple(DbcMember(path, digest) for path, digest in zip(paths, hashes)),
                   excluded_keys)

    @property
    def paths(self):
        return tuple(member.path for member in self.members)

    @property
    def configuration_digest(self):
        if any(member.sha256 is None for member in self.members):
            return None
        identities = sorted({
            (os.path.normcase(os.path.realpath(member.path)), member.sha256)
            for member in self.members
        })
        encoded = json.dumps([1, identities, self.excluded_keys], ensure_ascii=True)
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()

    def to_payload(self):
        return {
            "members": [{"path": member.path, "sha256": member.sha256} for member in self.members],
            "excluded_keys": list(self.excluded_keys),
        }

    @classmethod
    def from_payload(cls, payload):
        if not isinstance(payload, dict) or set(payload) != {"members", "excluded_keys"}:
            raise ValueError("无效的 DBC 解码配置")
        members = payload["members"]
        keys = payload["excluded_keys"]
        if (not isinstance(members, (list, tuple)) or not isinstance(keys, (list, tuple))
                or any(not isinstance(member, dict) or set(member) != {"path", "sha256"}
                       for member in members)):
            raise ValueError("无效的 DBC 解码配置成员")
        return cls(tuple(DbcMember(**member) for member in members), tuple(keys))


def resolve_can_binding(dbc_paths=None, excluded_keys=None, *, dbc_binding=None):
    if dbc_binding is not None:
        if isinstance(dbc_binding, CanDecodeBinding):
            return dbc_binding
        return CanDecodeBinding.from_payload(dbc_binding)
    if dbc_paths:
        return CanDecodeBinding.from_paths(dbc_paths, excluded_keys or ())
    return None
