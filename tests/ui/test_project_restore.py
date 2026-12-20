"""Replay mapping from saved references and facts without a live MainWindow."""
from types import SimpleNamespace

from mf4_analyzer.ui.main_window import project_restore as restore
from mf4_analyzer.ui.main_window._state_holders import ProjectFileRestoreResult
from mf4_analyzer.ui.project_source_match import (
    LEVEL_EVIDENCE, LEVEL_IDENTITY, LEVEL_UNVERIFIED, SourceCandidateFact,
)


def _ref(fid, group="", channels=("rpm",)):
    return SimpleNamespace(fid=fid, path_abs="/test/shared.mat", source_group=group,
                           channel_order=channels, channel_edits=())


def _source(fid, group="", channels=("rpm",)):
    return SourceCandidateFact(fid, group, frozenset(channels), None)


def test_reordered_duplicate_labels_and_missing_group_preserve_saved_order():
    refs = [_ref("A", "first"), _ref("B", "second"), _ref("C", "third")]
    result = ProjectFileRestoreResult()
    pairs = restore.resolve_group(refs, [_source("x", "third"), _source("y", "first")], result)
    assert [(ref.fid, match.candidate_key, match.level) for ref, match in pairs] == [
        ("A", "y", LEVEL_IDENTITY), ("C", "x", LEVEL_IDENTITY),
    ]
    assert result.fid_map == {"A": "y", "C": "x"}
    assert result.missing_old_fids == ["B"]
    assert result.missing_sources == ["shared.mat (second)"]
    assert not result.missing_paths
    assert not restore.resolve_group([_ref("D")], [], result)
    assert result.missing_paths == ["/test/shared.mat"]
    assert result.missing_old_fids == ["B", "D"]


def test_derived_name_is_not_loader_evidence_and_ties_remain_unverified():
    refs = [_ref("a", channels=("rpm", "copy")), _ref("b", channels=("speed",))]
    refs[0].channel_edits = [{"op": "derive", "name": "copy"}]
    result = ProjectFileRestoreResult()
    candidates = [_source("x", channels=("speed",)), _source("y")]
    pairs = restore.resolve_group(refs, candidates, result)
    assert [match.level for _, match in pairs] == [LEVEL_EVIDENCE, LEVEL_EVIDENCE]
    assert result.fid_map == {"a": "y", "b": "x"}
    pairs = restore.resolve_group([_ref("c"), _ref("d")], [_source("z"), _source("w")], result)
    assert [match.level for _, match in pairs] == [LEVEL_UNVERIFIED, LEVEL_UNVERIFIED]
    assert not any(restore.is_verified(match) for _, match in pairs)
    assert result.fid_map["c"] == "z" and not result.missing_old_fids


def test_same_log_with_different_decode_intent_and_changed_digest():
    member = SimpleNamespace(paths=("a.dbc",), sha256="saved", state="resolved")
    opts = dict(project_dbc_members=[member], blf_dbc_paths=["a.dbc"],
                blf_dbc_excluded_keys=(), project_can_raw=False)
    raw = dict(opts, project_dbc_members=[], blf_dbc_paths=[], project_can_raw=True)
    excluded = dict(opts, blf_dbc_excluded_keys=("0x123",))
    assert len({restore.source_key("a.blf", opt) for opt in (opts, raw, excluded)}) == 3
    metadata = dict(dbc_paths=["a.dbc"], dbc_binding={"members": [{"sha256": "saved"}]})
    assert not restore.dbc_binding_changed(metadata, opts)
    assert restore.dbc_binding_changed(metadata, excluded)
    metadata["dbc_binding"]["members"][0]["sha256"] = "new"
    assert restore.dbc_binding_changed(metadata, opts)
    assert not restore.dbc_binding_changed({}, raw)


def test_native_candidate_does_not_read_file_rate_or_derive_signal_names_from_labels():
    class Native:
        is_native = True
        source_metadata = {"group_id": "clock-a"}
        channels = ("Time", "rpm", "speed")

        def get_signal_channels(self):
            return ["rpm", "speed"]

        @property
        def fs(self):
            raise AssertionError("native data has no shared clock")

    assert restore.candidate_fact("new", Native()) == _source("new", "clock-a", ("rpm", "speed"))
