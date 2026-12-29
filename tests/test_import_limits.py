"""Allocation contracts reject bad declarations before touching arrays."""
import errno

import pytest

from mf4_analyzer.io.import_limits import (
    ImportBudget, ImportLimits, ImportResourceError, budget_context,
    default_limits, get_import_budget,
)


def test_cumulative_allocation_rejects_before_reserving():
    budget = ImportBudget(ImportLimits(max_memory_bytes=64))
    budget.reserve_array((4,), "float64", label="time")
    budget.reserve(32, label="signal")
    with pytest.raises(ImportResourceError) as caught:
        budget.reserve(1, label="copy")
    assert caught.value.requested_bytes == 65
    assert budget.used_bytes == 64


def test_once_memory_budget_uses_complete_estimate_and_live_reserve(monkeypatch):
    from mf4_analyzer.io import import_limits as limits

    gib = 1 << 30
    mib = 1 << 20
    ordinary = ImportLimits(2 * gib, gib)
    estimate = dict(version=1, basis="blf", ledger_bytes=2350 * mib, worker_bytes=2000 * mib,
                    output_bytes=1025 * mib, receive_bytes=2100 * mib, prepare_bytes=110 * mib)
    monkeypatch.setitem(limits._IMPORT_MEMORY_CALIBRATIONS, ("darwin", False, "blf"),
                        limits.ImportMemoryCalibration(128 * mib, 64 * mib, gib, 4 * gib))

    def assess(*, available=3500 * mib, facts=estimate, lower_bound=2400 * mib,
               monitoring=True, frozen=False):
        return limits.plan_import_memory_attempt(
            facts, ordinary, format_key="blf", minimum_ledger=lower_bound,
            platform="darwin", monitoring_ready=monitoring, available=available, frozen=frozen,
        )

    decision = assess(available=3424 * mib)
    assert decision.attempt.limits.max_memory_bytes == 2400 * mib
    assert decision.attempt.limits.max_output_bytes == 1025 * mib
    assert decision.attempt.worker_bytes == 2192 * mib
    assert decision.attempt.prepare_bytes == 110 * mib
    assert decision.required == 3424 * mib
    legacy = assess(available=3424 * mib - 1)
    assert legacy.attempt is None and legacy.start_required_bytes is None
    assert assess(facts={**estimate, "output_bytes": 2**62}).attempt is None
    assert assess(facts={**estimate, "ledger_bytes": True}).attempt is None
    assert assess(facts={**estimate, "basis": "mf4_shared"}).attempt is None
    assert assess(facts={**estimate, "prepare_bytes": 1300 * mib}).attempt is None
    assert assess(facts={**estimate, "version": 2}).attempt is None
    assert assess(lower_bound=5 * gib, available=10 * gib).attempt is None
    assert assess(monitoring=False).attempt is None
    assert assess(frozen=True).attempt is None
    assert limits.import_memory_format("load_can_log", "log.ASC") == "canoe_asc"
    assert limits.import_memory_format("load_ascii", "log.ASC") == "table_ascii"
    assert limits.import_memory_format("load_mf4", "legacy.mdf") is None


@pytest.mark.parametrize("frozen", [False, True])
def test_l034_same_available_controls_preflight_and_choice(monkeypatch, frozen):
    from mf4_analyzer.io import import_limits as limits

    monkeypatch.setattr(limits, "machine", lambda: "AMD64")
    mib = 1 << 20
    estimate = dict(version=1, basis="blf", ledger_bytes=1_678_642_999,
                    worker_bytes=2_211_960_719, output_bytes=883_079_490,
                    receive_bytes=1_101_300_482, prepare_bytes=209_832_384)
    decoded, decode_memory = 874_292_600, 1_538_756_295
    needed = limits.can_decode_required_bytes(decoded, decode_memory)
    assert needed == 1_748_585_200

    def open_at(available):
        monkeypatch.setattr(limits, "_available_memory_bytes", lambda: available)
        ordinary = limits.BlfDecodeLimits.current(default_limits(), needed_bytes=needed)
        refusal = limits.can_decode_budget_refusal(decoded, decode_memory, ordinary)
        if refusal is None:
            return None
        return limits.plan_import_memory_attempt(
            estimate, ImportLimits(ordinary.max_memory_bytes, ordinary.max_output_bytes),
            format_key="blf", minimum_ledger=refusal.requested, platform="win32",
            monitoring_ready=True, available=available, frozen=frozen,
        )

    for available in (4_493_889_536, 4430 * mib, 2304 * mib, 4_627_879_822,
                      4_627_879_823, 4_627_879_824, 4_662_893_866):
        decision = open_at(available)
        assert decision.attempt is not None
        assert decision.required == 4_627_879_823
        assert decision.start_required_bytes == 2304 * mib
        assert decision.attempt.start_required_bytes == decision.start_required_bytes
        assert decision.attempt.limits.max_memory_bytes == 2_480_396_175
        assert decision.attempt.limits.max_output_bytes == 883_079_490
    low = open_at(2304 * mib - 1)
    assert low.attempt is None and low.start_required_bytes == 2304 * mib
    assert "还差 1 MiB" in low.user_text()
    assert "2,048 MiB" in low.user_text()
    assert "2,304 MiB" in low.user_text()
    assert "4,414 MiB" in low.user_text()
    assert "至少需要 4,414 MiB" not in low.user_text()
    assert open_at(4_662_893_867) is None
    assert open_at(4_662_893_868) is None


@pytest.mark.parametrize("frozen", [False, True])
def test_windows_x64_blf_can_offer_guarded_attempt_over_default_cap(monkeypatch, frozen):
    from mf4_analyzer.io import import_limits as limits

    monkeypatch.setattr(limits, "machine", lambda: "AMD64")
    mib = 1 << 20
    ordinary = ImportLimits(2048 * mib, 1024 * mib)
    estimate = dict(version=1, basis="blf", ledger_bytes=2400 * mib, worker_bytes=2240 * mib,
                    output_bytes=1040 * mib, receive_bytes=1350 * mib)

    def assess(*, available=4544 * mib, monitoring=True, minimum_ledger=2400 * mib):
        return limits.plan_import_memory_attempt(
            estimate, ordinary, format_key="blf", minimum_ledger=minimum_ledger,
            platform="win32", monitoring_ready=monitoring, available=available, frozen=frozen,
        )

    decision = assess()
    assert decision.attempt is not None
    assert decision.attempt.limits.max_memory_bytes == 2496 * mib
    assert decision.attempt.reserve_bytes == 2048 * mib
    assert assess(available=4544 * mib - 1).attempt is not None
    assert assess(available=2304 * mib - 1).attempt is None
    for denied in (assess(monitoring=False), assess(available=None),
                   assess(available=8 << 30, minimum_ledger=2560 * mib + 1)):
        assert denied.attempt is None and denied.start_required_bytes is None
    monkeypatch.setattr(limits, "machine", lambda: "ARM64")
    denied = assess()
    assert denied.attempt is None and denied.start_required_bytes is None


def test_staged_start_keeps_receive_peak_in_full_estimate_and_cap(monkeypatch):
    from mf4_analyzer.io import import_limits as limits

    mib = 1 << 20
    key = ("darwin", False, "csv")
    calibration = limits.ImportMemoryCalibration(128 * mib, 64 * mib, 1024 * mib, 4096 * mib,
                                                  staged_start=True)
    monkeypatch.setitem(limits._IMPORT_MEMORY_CALIBRATIONS, key, calibration)
    estimate = dict(version=1, basis="csv", ledger_bytes=1200 * mib, worker_bytes=900 * mib,
                    output_bytes=500 * mib, receive_bytes=2000 * mib)

    def assess(facts):
        return limits.plan_import_memory_attempt(
            facts, ImportLimits(), format_key="csv", platform="darwin",
            available=1216 * mib, monitoring_ready=True,
        )

    decision = assess(estimate)
    assert decision.required == 3024 * mib
    assert decision.attempt.start_required_bytes == 1216 * mib
    assert decision.attempt.limits.max_memory_bytes == 1200 * mib
    assert decision.attempt.receive_bytes == 2000 * mib
    for invalid in (dict(estimate, receive_bytes=4096 * mib + 1),
                    {k: v for k, v in estimate.items() if k != "worker_bytes"}):
        denied = assess(invalid)
        assert denied.attempt is None and denied.start_required_bytes is None


def test_ruled_out_attempts_explain_themselves_without_internal_terms():
    from mf4_analyzer.io import import_limits as limits

    mib = 1 << 20
    estimate = dict(version=1, basis="csv", ledger_bytes=1200 * mib, worker_bytes=900 * mib,
                    output_bytes=500 * mib, receive_bytes=2000 * mib)

    def assess(facts, **kwargs):
        options = dict(format_key="csv", platform="darwin", available=8192 * mib,
                       monitoring_ready=True)
        return limits.plan_import_memory_attempt(facts, ImportLimits(), **{**options, **kwargs})

    calibration = limits.ImportMemoryCalibration(128 * mib, 64 * mib, 1024 * mib, 4096 * mib)
    unsupported = assess(estimate, platform="no-such-platform")
    assert unsupported == limits.ImportMemoryDecision.unsupported(8192 * mib)
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(limits._IMPORT_MEMORY_CALIBRATIONS, ("darwin", False, "csv"), calibration)
        over_cap = assess(dict(estimate, receive_bytes=4096 * mib + 1))
        assert "4,096 MiB" in over_cap.reason
        assert not assess(estimate, available=2048 * mib).attempt_ruled_out
        assert not assess(estimate, monitoring_ready=False).attempt_ruled_out
    for decision in (unsupported, over_cap, assess({}), assess(dict(estimate, output_bytes=2100 * mib))):
        assert decision.attempt is None and decision.attempt_ruled_out
        assert "拆分" in decision.reason
        # None of these is lifted by freeing memory or by pressing recheck.
        for wrong in ("扩额", "验证", "运行环境", "释放", "关闭", "重新检查", "仅本次尝试"):
            assert wrong not in decision.reason


@pytest.mark.parametrize("ruled_out", [False, True])
def test_memory_advice_stops_at_the_automatic_cap_only_without_an_attempt(ruled_out):
    from mf4_analyzer.io.import_limits import resource_user_text

    mib = 1 << 20

    def text(requested):
        return resource_user_text(ImportResourceError("csv", requested, 1024 * mib),
                                  attempt_ruled_out=ruled_out)

    assert "可关闭不需要的来源或其他占用内存的程序" in text(2048 * mib)
    over = text(3000 * mib)
    assert ("可关闭不需要的来源或其他占用内存的程序" in over) is not ruled_out
    if ruled_out:
        assert over == (
            "本次未导入此文件。预计导入资源需求约3000 MiB，超过单次导入的上限（约2048 MiB）。\n"
            "关闭其他程序不会提高这个上限。")
        assert "需求已超过单次导入的上限（约2048 MiB）" in text(2048 * mib + 1)


@pytest.mark.parametrize("shape", [(-1,), (2**63,), (2**32, 2**32)])
def test_bad_shapes_never_reach_allocation(shape):
    with pytest.raises((ValueError, ImportResourceError)):
        ImportBudget(ImportLimits(max_memory_bytes=1024)).reserve_array(
            shape, "float64", label="declared array")


def test_budget_context_restores_even_after_failure():
    with budget_context(ImportLimits(max_memory_bytes=80)) as outer:
        assert get_import_budget() is outer
        with budget_context(ImportLimits(max_memory_bytes=8)) as inner:
            assert get_import_budget() is inner
        assert get_import_budget() is outer
    assert get_import_budget() is not outer


def test_copy_cost_and_channel_limit_are_explicit():
    budget = ImportBudget(ImportLimits(max_memory_bytes=100, max_channels=2))
    with pytest.raises(ImportResourceError):
        budget.reserve_array((8,), "float64", copies=2, label="conversion")
    with pytest.raises(ImportResourceError):
        budget.check_channels(3, label="channels")


def test_default_limits_reserve_parent_memory_and_have_deadline():
    limits = default_limits()
    assert 0 < limits.max_output_bytes <= limits.max_memory_bytes // 2
    assert limits.timeout_seconds > 0
    assert 0 < limits.cancel_grace_seconds <= 2


SCREENSHOT_REQUESTED = 638_740_162
SCREENSHOT_LIMIT = 498_988_944
BAIT_MESSAGE = "导入资源超过预算：bait，请求 638,740,162，上限 498,988,944"


def _limits_api():
    from mf4_analyzer.io import import_limits as limits
    return limits


def test_legacy_positional_call_keeps_byte_fields_and_message():
    error = ImportResourceError("copy", 65, 64)
    assert error.requested_bytes == 65
    assert error.limit_bytes == 64
    assert "copy" in str(error)
    assert "65" in str(error)
    limits = _limits_api()
    assert error.resource_kind == "memory_estimate"
    assert error.unit == "bytes"
    assert error.requested == 65
    assert error.limit == 64
    assert limits.resource_recheck_allowed(error) is True


def test_channel_count_is_not_reported_as_mib():
    limits = _limits_api()
    budget = ImportBudget(ImportLimits(max_memory_bytes=10**9, max_channels=2))
    with pytest.raises(ImportResourceError) as caught:
        budget.check_channels(3, label="channels")
    error = caught.value
    assert error.resource_kind == "channel_count"
    assert error.unit == "count"
    assert error.requested == 3
    assert error.limit == 2
    assert error.requested_bytes is None
    assert error.limit_bytes is None
    text = limits.resource_user_text(error)
    assert "MiB" not in text
    assert "通道" in text
    assert "3" in text and "2" in text
    assert "recheck_retry" not in limits.resource_action_ids(error)
    assert "释放" not in text


def test_memory_estimate_copy_uses_structured_fields_not_the_label():
    limits = _limits_api()
    error = ImportResourceError(
        "MDF shared-axis conversion/alignment/frame",
        1,
        2,
        resource_kind="memory_estimate",
        unit="bytes",
        requested=SCREENSHOT_REQUESTED,
        limit=SCREENSHOT_LIMIT,
        phase="mdf_shared_axis",
        estimate_basis="cumulative_admission",
        components=(
            ("record-buffer", 36_601_314, "bytes"),
            ("channel-catalog", 2_197_504, "bytes"),
            ("shared-axis", 599_941_344, "bytes"),
        ),
    )
    assert "请求 1" in str(error) or "638,740,162" in str(error)
    text = limits.resource_user_text(error)
    assert text == (
        "本次未导入此文件。预计导入资源需求约609 MiB，当前预算约476 MiB。\n"
        "可关闭不需要的来源或其他占用内存的程序。"
    )
    assert "MDF shared-axis conversion/alignment/frame" not in text
    assert "shared-axis" not in text
    assert "alignment" not in text
    assert "已分配" not in text
    assert "释放" not in text
    assert "139,751,218" not in text
    assert "139751218" not in text
    detail = limits.resource_technical_detail(error, request_id="abc123")
    assert "638,740,162" in detail
    assert "498,988,944" in detail
    assert "36,601,314" in detail
    assert "2,197,504" in detail
    assert "599,941,344" in detail
    assert "mdf_shared_axis" in detail
    assert "cumulative_admission" in detail
    assert "MDF shared-axis conversion/alignment/frame" in detail
    assert "abc123" in detail
    assert "日志定位" in detail
    assert limits.resource_action_ids(error) == (
        "close", "toggle_details",
    )
    assert all(action.isascii() for action in limits.resource_action_ids(error))


def test_user_text_ignores_contradictory_numbers_in_the_message():
    limits = _limits_api()
    facts = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "memory_estimate",
        "unit": "bytes",
        "requested": SCREENSHOT_REQUESTED,
        "limit": SCREENSHOT_LIMIT,
    })
    text = limits.resource_user_text(facts, message="请求 1，上限 2")
    assert "约609 MiB" in text
    assert "约476 MiB" in text
    assert "请求 1" not in text


@pytest.mark.parametrize("payload", [
    None,
    "resource_limit",
    5,
    ["memory_estimate"],
    True,
    {"schema": 1},
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes"},
    {"resource_kind": "memory_estimate", "unit": "bytes", "requested": None, "limit": None},
])
def test_missing_resource_fields_say_estimate_unavailable(payload):
    limits = _limits_api()
    facts = limits.parse_resource_envelope(payload)
    assert facts.requested is None
    assert facts.limit is None
    assert facts.numbers_available is False
    text = limits.resource_user_text(facts, message=BAIT_MESSAGE)
    assert "未提供估算" in text
    assert "609" not in text
    assert "476" not in text
    assert "MiB" not in text
    assert facts.recheck_allowed is False or facts.resource_kind == "memory_estimate"


@pytest.mark.parametrize("payload", [
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": -1, "limit": SCREENSHOT_LIMIT},
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": True, "limit": SCREENSHOT_LIMIT},
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": "638740162", "limit": "498988944"},
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": 1.5, "limit": SCREENSHOT_LIMIT},
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": 10**30, "limit": SCREENSHOT_LIMIT},
    {"schema": 1, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": SCREENSHOT_REQUESTED, "limit": -5},
    {"schema": 99, "resource_kind": "memory_estimate", "unit": "bytes",
     "requested": SCREENSHOT_REQUESTED, "limit": SCREENSHOT_LIMIT},
])
def test_bad_resource_fields_do_not_invent_amounts(payload):
    limits = _limits_api()
    facts = limits.parse_resource_envelope(payload)
    assert facts.numbers_available is False
    assert facts.requested is None or facts.limit is None or facts.supported is False
    text = limits.resource_user_text(facts, message=BAIT_MESSAGE)
    assert "未提供估算" in text
    assert "609" not in text
    assert "476" not in text
    assert "MiB" not in text


def test_unsupported_kind_keeps_original_wording_and_drops_recheck():
    limits = _limits_api()
    facts = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "gpu_memory",
        "unit": "bytes",
        "requested": SCREENSHOT_REQUESTED,
        "limit": SCREENSHOT_LIMIT,
        "recheck_allowed": True,
        "please_free_ram": True,
    })
    assert facts.supported is False
    assert facts.recheck_allowed is False
    assert facts.numbers_available is False
    text = limits.resource_user_text(facts, message="原始说明：控制器拒绝了这一次写入")
    assert "未提供估算" in text
    assert "控制器拒绝了这一次写入" in text
    assert "约609" not in text
    assert "MiB" not in text
    assert "预计导入资源需求" not in text
    assert "recheck_retry" not in limits.resource_action_ids(facts)
    detail = limits.resource_technical_detail(facts, message="原始说明：控制器拒绝了这一次写入")
    assert "gpu_memory" in detail
    assert "控制器拒绝了这一次写入" in detail
    assert "日志定位" in detail


def test_disk_copy_is_not_the_memory_estimate_copy():
    limits = _limits_api()
    memory = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "memory_estimate",
        "unit": "bytes",
        "requested": SCREENSHOT_REQUESTED,
        "limit": SCREENSHOT_LIMIT,
        "phase": "admission",
        "estimate_basis": "cumulative_admission",
    })
    disk = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "temp_disk",
        "unit": "bytes",
        "phase": "storage",
        "estimate_basis": "os_enospc",
        "recheck_allowed": True,
    })
    memory_text = limits.resource_user_text(memory)
    disk_text = limits.resource_user_text(disk, message="No space left on device")
    assert "预计导入资源需求" in memory_text
    assert "磁盘" in disk_text
    assert "预计导入资源需求" not in disk_text
    assert "磁盘" not in memory_text
    assert "MiB" not in disk_text
    assert "未提供估算" in disk_text
    assert "No space left on device" in disk_text or "No space left on device" in limits.resource_technical_detail(disk, message="No space left on device")
    assert limits.resource_recheck_allowed(memory) is True
    assert limits.resource_recheck_allowed(disk) is False
    assert limits.resource_action_ids(disk) == ("close", "toggle_details")


def test_attempt_stop_identifies_phase_and_does_not_round_away_shortfall():
    limits = _limits_api()
    reserve = 2048 << 20
    facts = dict(schema=1, resource_kind="import_memory_pressure", unit="bytes",
                 requested=reserve - 1, limit=reserve, phase="校验并接收读取结果")
    text = limits.resource_user_text(facts)
    assert "2,047 MiB" in text and "2,048 MiB" in text
    assert facts["phase"] in text
    monitor = dict(schema=1, resource_kind="import_monitor_unavailable", unit="bytes",
                   phase="启动读取进程")
    assert monitor["phase"] in limits.resource_user_text(monitor)


def test_file_count_and_worker_memory_stay_in_their_own_units():
    limits = _limits_api()
    files = limits.parse_resource_envelope({
        "schema": 1, "resource_kind": "file_count", "unit": "count",
        "requested": 12, "limit": 8,
    })
    text = limits.resource_user_text(files)
    assert "MiB" not in text
    assert "文件" in text
    assert "12" in text and "8" in text
    assert "recheck_retry" not in limits.resource_action_ids(files)
    watched = limits.parse_resource_envelope({
        "schema": 1, "resource_kind": "worker_memory", "unit": "bytes",
        "requested": 600 * 1024 * 1024, "limit": SCREENSHOT_LIMIT,
        "estimate_basis": "worker_rss", "phase": "读取数据",
    })
    watched_text = limits.resource_user_text(watched)
    assert "监测" in watched_text
    assert "预计导入资源需求" not in watched_text
    assert "释放" not in watched_text
    assert "recheck_retry" not in limits.resource_action_ids(watched)
    output = limits.parse_resource_envelope({
        "schema": 1, "resource_kind": "output_transfer", "unit": "bytes",
        "phase": "transfer", "estimate_basis": "transport_limit",
    })
    output_text = limits.resource_user_text(output)
    assert "未提供估算" in output_text
    assert "MiB" not in output_text
    assert "预计导入资源需求" not in output_text
    assert "传输" in output_text or "输出" in output_text


def test_mismatched_unit_is_not_compared_or_shown_as_mib():
    limits = _limits_api()
    facts = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "channel_count",
        "unit": "bytes",
        "requested": 3_000_000,
        "limit": 2,
    })
    assert facts.numbers_available is False
    text = limits.resource_user_text(facts, message=BAIT_MESSAGE)
    assert "MiB" not in text
    assert "未提供估算" in text
    assert "609" not in text
    matched = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "channel_count",
        "unit": "count",
        "requested": 3_000_000,
        "limit": 2,
    })
    assert matched.numbers_available is True
    matched_text = limits.resource_user_text(matched)
    assert "MiB" not in matched_text
    assert "3,000,000" in matched_text
    assert "通道" in matched_text


def test_bad_components_and_overlong_fields_are_bounded():
    limits = _limits_api()
    facts = limits.parse_resource_envelope({
        "schema": 1,
        "resource_kind": "memory_estimate",
        "unit": "bytes",
        "requested": SCREENSHOT_REQUESTED,
        "limit": SCREENSHOT_LIMIT,
        "phase": "p" * 5000,
        "estimate_basis": "b" * 5000,
        "label": "L" * 5000,
        "components": (
            [{"name": "n" * 5000, "amount": 1, "unit": "bytes"}] * 40
            + [{"name": "bad", "amount": -1, "unit": "bytes"},
               {"name": "string", "amount": "12", "unit": "bytes"},
               "nope"]
        ),
    })
    assert facts.numbers_available is True
    assert len(facts.phase) <= 120
    assert len(facts.estimate_basis) <= 80
    assert len(facts.label) <= 240
    assert 0 < len(facts.components) <= 32
    assert all(len(item.name) <= 200 and item.amount >= 0 for item in facts.components)
    assert all(item.name != "bad" and item.name != "string" for item in facts.components)
    text = limits.resource_user_text(facts)
    assert "约609 MiB" in text
    assert "L" * 241 not in text


def test_memory_error_helper_does_not_invent_bytes():
    limits = _limits_api()
    envelope = limits.envelope_for_known_resource(MemoryError("injected parser failure"))
    assert envelope["resource_kind"] == "memory_error"
    assert "requested" not in envelope
    assert "limit" not in envelope
    facts = limits.parse_resource_envelope(envelope)
    text = limits.resource_user_text(facts, message="injected parser failure")
    assert "未提供估算" in text
    assert "MiB" not in text
    assert facts.requested is None
    assert facts.limit is None
    assert facts.recheck_allowed is False
    disk = limits.envelope_for_known_resource(OSError(errno.ENOSPC, "No space left on device"))
    assert disk["resource_kind"] == "temp_disk"
    assert "requested" not in disk
    assert "limit" not in disk


def test_timeout_is_not_the_memory_recheck_action():
    limits = _limits_api()
    from mf4_analyzer.io.import_process import ImportProcessError
    error = ImportProcessError("timeout", "等待导入资源超过时间预算", stage="等待读取资源")
    assert limits.resource_action_ids(error) == ()
    assert limits.resource_recheck_allowed(error) is False
    assert "recheck_retry" not in limits.resource_action_ids(error)
    assert "延长" not in "".join(limits.resource_action_ids(error))


def test_windows_memory_query_initializes_structure_length(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from mf4_analyzer import system_memory
    from mf4_analyzer.io import import_limits as limits

    def unsupported(_name):
        raise ValueError("not available on Windows")

    def query(pointer):
        status = pointer._obj
        assert status.length == ctypes.sizeof(status)
        status.total_phys = 16 * 1024 ** 3
        status.available_phys = 8 * 1024 ** 3
        return 1

    monkeypatch.setattr(system_memory.os, "sysconf", unsupported, raising=False)
    monkeypatch.setattr(system_memory.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(
        GlobalMemoryStatusEx=query)), raising=False)
    assert limits.default_limits().max_memory_bytes == 2 * 1024 ** 3


def test_analysis_request_ceiling_does_not_raise_or_touch_used_bytes():
    from mf4_analyzer.io.import_limits import (
        active_import_budget, analysis_request_byte_limit, budget_context,
    )

    assert active_import_budget() is None
    assert analysis_request_byte_limit() == 512 * 1024 ** 2
    small = ImportBudget(ImportLimits(max_memory_bytes=1000, max_output_bytes=500))
    assert analysis_request_byte_limit(small) == 1000
    assert small.used_bytes == 0
    huge = ImportBudget(ImportLimits(max_memory_bytes=2 * 1024 ** 3, max_output_bytes=1024 ** 3))
    assert analysis_request_byte_limit(huge) == 512 * 1024 ** 2
    with budget_context(ImportLimits(max_memory_bytes=4096, max_output_bytes=2048)) as budget:
        assert active_import_budget() is budget
        assert analysis_request_byte_limit() == 4096
    assert active_import_budget() is None


def test_analysis_request_release_is_idempotent_and_leaves_import_used_bytes():
    budget = ImportBudget(ImportLimits(max_memory_bytes=5000, max_output_bytes=2500))
    budget.reserve(100, label="import-copy")
    token = budget.open_analysis_request(200, label="prepare")
    assert budget.analysis_request_outstanding() == 200
    assert budget.used_bytes == 100
    budget.release_analysis_request(token)
    budget.release_analysis_request(token)
    assert budget.analysis_request_outstanding() == 0
    assert budget.used_bytes == 100
    with pytest.raises(ImportResourceError):
        budget.open_analysis_request(5001, label="too-big")
    assert budget.analysis_request_outstanding() == 0
    assert budget.used_bytes == 100


def test_head_hdf_once_policy_exact_boundary_and_default_ceiling():
    from mf4_analyzer.io import import_limits as limits

    MiB = 1 << 20
    estimate = limits.HeadHdfMemoryEstimate(
        read=1000 * MiB, build=1300 * MiB, write=670 * MiB,
        disk=700 * MiB, numeric=1300 * MiB, prepare_extra=80 * MiB,
    )
    defaults = limits.ImportLimits(2048 * MiB, 1024 * MiB)
    payload = limits.ImportResourceError(
        "HEAD HDF", estimate.admission_bytes, defaults.max_memory_bytes,
        phase=estimate.phase, estimate_basis=limits.HEAD_HDF_ESTIMATE_BASIS,
        head_hdf_memory=estimate,
    ).to_envelope()
    facts = limits.parse_resource_envelope(payload)
    config = dict(platform="win32", monitoring_ready=True)
    boundary = (2600 + 80 + 384) * MiB
    allow = limits.plan_head_hdf_attempt(facts, defaults, available=boundary, **config)
    assert allow.attempt.limits.max_memory_bytes == 2600 * MiB
    assert allow.attempt.limits.max_output_bytes == 1300 * MiB
    assert allow.attempt.receive_bytes == 2680 * MiB
    assert limits.plan_head_hdf_attempt(facts, defaults, available=boundary - 1, **config).attempt is None
    assert limits.plan_head_hdf_attempt(facts, defaults, available=None, **config).attempt is None
    assert limits.plan_head_hdf_attempt(
        facts, defaults, available=boundary, platform="win32", monitoring_ready=False,
    ).attempt is None

    for modified in (
        dict(payload, unit="count"),
        dict(payload, phase="admission"),
        dict(payload, estimate_basis="cumulative_admission"),
        dict(payload, schema=True),
        dict(payload, debug=True),
        dict(payload, head_hdf_memory={"read": 10}),
        dict(payload, head_hdf_memory=dict(payload["head_hdf_memory"], read=True)),
        dict(payload, head_hdf_memory=dict(payload["head_hdf_memory"], read=2**63)),
    ):
        assert limits.parse_resource_envelope(modified).head_hdf_memory is None


# ---------------------------------------------------------------------------
# CAN log decode budget wording (follow-up plan 2026-12-10 T5)
# ---------------------------------------------------------------------------

_MIB = 1024 ** 2


@pytest.mark.parametrize("available, budget_mib, guarded", [
    (0, 0, False),
    (2 << 30, 512, False),
    (3 << 30, 1024, True),
    (4 << 30, 1536, True),
    (5_744_119_808, 2048, True),
    (8 << 30, 2048, False),
    (None, 512, False),
])
def test_blf_auto_budget_preserves_other_limits_and_replays_full_decode(
    monkeypatch, available, budget_mib, guarded,
):
    from mf4_analyzer.io import import_limits as policy

    base = ImportLimits(max_channels=1234, timeout_seconds=91, cancel_grace_seconds=.5,
                        max_manifest_bytes=789)
    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: available)
    limits = policy.BlfDecodeLimits.current(base, needed_bytes=1_844_601_600)
    assert limits.max_memory_bytes == max(2, budget_mib * _MIB)
    assert limits.max_output_bytes == limits.max_memory_bytes // 2
    assert limits.max_channels == 1234 and limits.timeout_seconds == 91
    assert limits.cancel_grace_seconds == .5 and limits.max_manifest_bytes == 789
    assert limits.reserve_bytes == (2 << 30 if guarded else 0)
    refused = policy.can_decode_budget_refusal(922_300_800, 1548 * _MIB, limits)
    if budget_mib == 2048:
        assert refused is None
    else:
        assert refused.requested == 1_844_601_600
        message = policy.resource_user_text(refused)
        if available is None:
            assert "无法" in message and "GiB" not in message
        else:
            assert "4.6 GiB" in message and "即可" not in message


@pytest.mark.parametrize("needed_mib, free", [(512, "2.0"), (1024, "3.0"), (2048, "5.4")])
def test_blf_budget_advice_inverts_each_constraint_and_observes_cap(monkeypatch, needed_mib, free):
    from mf4_analyzer.io import import_limits as policy

    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: 1 << 30)
    needed = needed_mib * _MIB
    limits = policy.BlfDecodeLimits.current(default_limits(), needed_bytes=needed)
    refusal = policy.can_decode_budget_refusal(1, needed, limits)
    assert f"{free} GiB" in policy.resource_user_text(refusal)
    impossible = policy.can_decode_budget_refusal(1, (2 << 30) + 1, limits)
    assert "空闲内存再多也不会提高" in policy.resource_user_text(impossible)


@pytest.mark.parametrize("kind", ["memory_estimate", "output_transfer"])
def test_blf_child_budget_advice_covers_retry_that_loses_expansion(monkeypatch, kind):
    from mf4_analyzer.io import import_limits as policy

    # A 1,200 MiB probe expands at 4 GiB, but at 5.3 GiB it fits the ordinary
    # share, leaving the actual 2,004 MiB requirement uncovered on retry.
    probe = 1200 * _MIB
    needed = 2004 * _MIB
    available = 4 << 30
    monkeypatch.setattr(policy, "_available_memory_bytes", lambda: available)
    limits = policy.BlfDecodeLimits.current(default_limits(), needed_bytes=probe)
    assert limits.reserve_bytes and limits.max_memory_bytes < needed
    factor = 2 if kind == "output_transfer" else 1
    refusal = ImportResourceError("CAN decoded signals", resource_kind=kind,
                                  requested=needed // factor, limit=limits.max_memory_bytes // factor)
    text = policy.resource_user_text(refusal, can_log_decode=True, blf_limits=limits)
    assert "7.9 GiB" in text
    available = (79 << 30) // 10
    retry = policy.BlfDecodeLimits.current(default_limits(), needed_bytes=probe)
    assert not retry.reserve_bytes and retry.max_memory_bytes >= needed


def test_can_pre_check_checks_both_the_budget_and_the_output_limit():
    from mf4_analyzer.io.import_limits import can_decode_budget_refusal

    limits = ImportLimits(max_memory_bytes=1000 * _MIB, max_output_bytes=500 * _MIB)
    assert can_decode_budget_refusal(400 * _MIB, 900 * _MIB, limits) is None
    assert can_decode_budget_refusal(None, 900 * _MIB, limits) is None
    over_output = can_decode_budget_refusal(600 * _MIB, 900 * _MIB, limits)
    assert over_output.requested == 1200 * _MIB      # twice the output: output limit is half
    assert over_output.limit == 1000 * _MIB
    over_memory = can_decode_budget_refusal(100 * _MIB, 1100 * _MIB, limits)
    assert over_memory.requested == 1100 * _MIB
    assert over_memory.code == "resource_limit"


def test_can_pre_check_text_names_size_limit_and_free_memory():
    from mf4_analyzer.io.import_limits import can_decode_budget_refusal, resource_user_text

    limits = ImportLimits(max_memory_bytes=412 * _MIB, max_output_bytes=206 * _MIB)
    text = resource_user_text(can_decode_budget_refusal(734 * _MIB, 1100 * _MIB, limits))
    assert text == (
        "本次未导入此文件。这份 CAN 日志按所选 DBC 解码需要约 1,468 MiB 导入内存"
        "（其中解码结果约 734 MiB），按当前空闲内存，单次导入最多约 412 MiB。"
        "关闭其他程序、空闲内存达到约 5.8 GB 后再打开即可；也可以换成只含所需报文的 DBC。")


def test_can_log_that_cannot_fit_the_capped_budget_says_so():
    from mf4_analyzer.io.import_limits import can_decode_budget_refusal, resource_user_text

    limits = ImportLimits(max_memory_bytes=2048 * _MIB, max_output_bytes=1024 * _MIB)
    text = resource_user_text(can_decode_budget_refusal(1500 * _MIB, 1100 * _MIB, limits))
    assert "空闲内存再多也不会提高" in text and "只含所需报文的 DBC" in text
    assert "GB" not in text


@pytest.mark.parametrize("label", [
    "CAN decoded signals", "CAN retained frames", "CAN retained frames (assembly)",
    "CAN decode working set (largest message)",
])
def test_can_decode_child_refusal_reads_like_the_pre_check_only_for_can_decodes(label):
    from mf4_analyzer.io.import_limits import resource_user_text

    refused = ImportResourceError(label, 2_101_253_601, 1_683_915_776)
    can_text = resource_user_text(refused, can_log_decode=True)
    assert can_text.startswith("本次未导入此文件。这份 CAN 日志按所选 DBC 解码至少需要约 2,004 MiB")
    assert "约 7.9 GB 以上后再打开" in can_text
    # The same ledger refusal outside a CAN decode keeps the general wording.
    assert resource_user_text(refused) == (
        "本次未导入此文件。预计导入资源需求约2004 MiB，当前预算约1606 MiB。\n"
        "可关闭不需要的来源或其他占用内存的程序。")


def test_can_decode_output_transfer_refusal_explains_without_numbers():
    from mf4_analyzer.io.import_limits import (
        output_transfer_envelope, parse_resource_envelope, resource_user_text,
    )

    facts = parse_resource_envelope(output_transfer_envelope(phase="transfer"))
    error = type("Failure", (), {"code": "resource_limit", "resource": facts})()
    text = resource_user_text(error, message="", can_log_decode=True)
    assert "CAN 日志" in text and "空闲内存" in text and "只含所需报文的 DBC" in text
    assert "输出上限" in resource_user_text(error, message="")
    assert "CAN" not in resource_user_text(error, message="")


# Cross-format import plan 2026-12-11 T1: the ledger behind a refusal stays
# bounded however many times one label is charged, and the parent (which keeps
# only the first 32 parsed components) still sees the item that tripped it.

def _envelope_after_refusal(budget, nbytes, label):
    with pytest.raises(ImportResourceError) as caught:
        budget.reserve(nbytes, label=label)
    return caught.value


def test_repeated_label_ledger_is_exact_and_bounded():
    import json
    from mf4_analyzer.io.import_limits import parse_resource_envelope

    budget = ImportBudget(ImportLimits(max_memory_bytes=52_000_000))
    for _ in range(250_000):
        budget.reserve(208, label="CAN retained frames")
    assert budget.used_bytes == 52_000_000
    error = _envelope_after_refusal(budget, 4_096, "CAN retained frames")
    assert budget.used_bytes == 52_000_000
    assert error.requested == 52_004_096
    assert error.limit == 52_000_000
    assert error.label == "CAN retained frames"
    assert len(error.components) <= 32
    assert sum(item.amount for item in error.components) == 52_004_096
    envelope = error.to_envelope()
    assert len(json.dumps(envelope).encode("utf-8")) < 64 * 1024
    facts = parse_resource_envelope(json.loads(json.dumps(envelope)))
    assert facts.requested == 52_004_096 and facts.limit == 52_000_000
    assert ("CAN retained frames", 4_096, "bytes") in [
        (item.name, item.amount, item.unit) for item in facts.components]
    assert len(budget._components) == 1
    assert budget.reserve_calls == 250_000


def test_refused_item_survives_the_parent_component_cut():
    from mf4_analyzer.io.import_limits import parse_resource_envelope

    budget = ImportBudget(ImportLimits(max_memory_bytes=40 * 1_000))
    for index in range(40):
        budget.reserve(1_000, label=f"stage {index:02d}")
    error = _envelope_after_refusal(budget, 7, "the refusal")
    facts = parse_resource_envelope(error.to_envelope())
    names = [item.name for item in facts.components]
    assert len(facts.components) == len(error.components) <= 32
    assert "the refusal" in names
    assert names[0] == "stage 00"  # first-seen order kept for what fits
    assert sum(item.amount for item in facts.components) == 40_007
    folded = [item for item in facts.components if item.name.startswith("其余")]
    assert len(folded) == 1 and folded[0].unit == "bytes"


def test_small_ledger_keeps_label_order_and_caller_components_last():
    budget = ImportBudget(ImportLimits(max_memory_bytes=100))
    budget.reserve(10, label="a")
    budget.reserve(20, label="b")
    budget.reserve(5, label="a")
    with pytest.raises(ImportResourceError) as caught:
        budget.reserve(80, label="c", components=(("extra", 3, "bytes"),))
    assert [(item.name, item.amount) for item in caught.value.components] == [
        ("a", 15), ("b", 20), ("c", 80), ("extra", 3)]


def test_in_memory_ledger_folds_labels_past_its_cap():
    budget = ImportBudget(ImportLimits(max_memory_bytes=10**9))
    for index in range(1_000):
        budget.reserve(index + 1, label=f"MAT var{index} native array")
    assert budget.used_bytes == sum(range(1, 1_001))
    assert len(budget._components) <= 65
    assert sum(amount for _label, amount, _unit in budget._components) == budget.used_bytes


@pytest.mark.parametrize("requested,limit", [
    (294_017_268, 294_017_024),
    (332_430_092, 332_429_312),
])
def test_cumulative_memory_refusal_does_not_claim_rounded_equal_totals(requested, limit):
    limits = _limits_api()
    budget = ImportBudget(ImportLimits(max_memory_bytes=limit))
    budget.reserve(limit - 1024, label="CSV text")
    with pytest.raises(ImportResourceError) as caught:
        budget.reserve(requested - budget.used_bytes, label="CSV table objects and row identity")
    facts = limits.parse_resource_envelope(caught.value.to_envelope())
    text = limits.resource_user_text(facts)
    assert text.count("MiB") == 1
    assert "超过" in text and "完整" in text
    detail = limits.resource_technical_detail(facts)
    assert f"{requested:,} bytes" in detail and f"{limit:,} bytes" in detail


def test_can_decode_needs_room_for_the_whole_process_not_only_its_ledger():
    from mf4_analyzer.io.import_limits import can_decode_budget_refusal, can_decode_required_bytes

    mib = 1 << 20
    decoded, ledger, process = 97 * mib, 421 * mib, 645 * mib
    assert can_decode_required_bytes(decoded, ledger, process) == process
    assert can_decode_required_bytes(decoded, ledger) == ledger
    assert can_decode_required_bytes(400 * mib, ledger, process) == 800 * mib

    def refuse(memory):
        return can_decode_budget_refusal(
            decoded, ledger, ImportLimits(memory, memory // 2), process)

    assert refuse(process) is None
    assert refuse(process - 2).requested == process
    # Without the process estimate only the ledger decides, as before.
    assert can_decode_budget_refusal(decoded, ledger, ImportLimits(ledger, ledger // 2)) is None
