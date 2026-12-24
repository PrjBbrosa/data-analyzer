from mf4_analyzer.ui.compute_feedback import ComputeOutcome, summarize_compute


def test_busy():
    assert summarize_compute(ComputeOutcome(), busy=True, section_label="时间-阶次") == (
        "info",
        "时间-阶次进行中，请稍候…",
    )


def test_nothing_to_do_returns_none():
    assert summarize_compute(ComputeOutcome()) is None


def test_all_cached():
    assert summarize_compute(ComputeOutcome(cached=3)) == (
        "info",
        "已用缓存结果（参数未变）· 3 图",
    )


def test_all_computed():
    assert summarize_compute(ComputeOutcome(computed=2), section_label="FFT") == (
        "success",
        "FFT完成 · 2 图",
    )


def test_mixed_computed_and_cached_counts_as_rendered_success():
    assert summarize_compute(
        ComputeOutcome(computed=1, cached=2), section_label="FFT-vs-Time"
    ) == ("success", "FFT-vs-Time完成 · 3 图")


def test_all_skipped_groups_reasons_by_first_seen_order():
    assert summarize_compute(
        ComputeOutcome(skipped=["信号过短", "缺转速", "信号过短"])
    ) == ("warning", "无可计算的图：2 个信号过短、1 个缺转速")


def test_partial_skip():
    assert summarize_compute(
        ComputeOutcome(computed=1, cached=1, skipped=["信号过短"])
    ) == ("warning", "2 图已出 · 1 图跳过（1 个信号过短）")


def test_all_failed():
    assert summarize_compute(ComputeOutcome(failed=2), section_label="FFT") == (
        "error",
        "FFT失败：2 个图计算出错",
    )


def test_partial_failure():
    assert summarize_compute(
        ComputeOutcome(computed=1, failed=2), section_label="FFT"
    ) == ("warning", "1 图已出 · 2 个出错")


def test_cached_and_failed_returns_warning_not_success():
    level, message = summarize_compute(ComputeOutcome(cached=1, failed=1))
    assert level == "warning"
    assert "已出" in message
    assert "出错" in message


def test_computed_cached_and_failed_returns_warning_not_success():
    level, message = summarize_compute(ComputeOutcome(computed=1, cached=1, failed=1))
    assert level == "warning"
    assert "2 图已出" in message
    assert "出错" in message


def test_skipped_and_failed_without_rendered_includes_skip_summary():
    assert summarize_compute(
        ComputeOutcome(skipped=["信号过短"], failed=1), section_label="FFT"
    ) == ("error", "FFT失败：1 个图计算出错；1 图跳过（1 个信号过短）")


def test_skipped_and_failed_with_rendered_includes_all_parts():
    level, message = summarize_compute(
        ComputeOutcome(computed=1, skipped=["信号过短"], failed=1)
    )
    assert level == "warning"
    assert "1 图已出" in message
    assert "1 图跳过（1 个信号过短）" in message
    assert "1 个出错" in message


def test_partial_results_turn_the_one_summary_into_a_warning():
    assert summarize_compute(
        ComputeOutcome(computed=2, partial=["只算了 1–2 s"]), section_label="FFT"
    ) == ("warning", "FFT完成 · 2 图 · 只算了 1–2 s")
    assert summarize_compute(ComputeOutcome(cached=1, partial=["a"])) == (
        "warning", "已用缓存结果（参数未变）· 1 图 · a",
    )
    level, message = summarize_compute(
        ComputeOutcome(computed=2, skipped=["信号过短"], partial=["a", "b"]))
    assert level == "warning"
    assert message.count("共同时段") == 1 and "2 图只计算了共同时段" in message
