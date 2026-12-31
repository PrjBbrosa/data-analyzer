import json
import re
from pathlib import Path

from mf4_analyzer.app_meta import APP_VERSION

HELP = Path(__file__).resolve().parents[1] / "mf4_analyzer" / "help"
MANUAL = HELP / "TraceLab-使用说明.html"
FRF_GUIDE = HELP / "frf-guide.html"
PUBLISHED_GUIDE = (
    Path(__file__).resolve().parents[1]
    / "docs" / "analyzer" / "user-guide" / "user-guide.html"
)


def _deck_data() -> dict:
    """Extract and parse the deckData JSON block from the main manual."""
    html = MANUAL.read_text(encoding="utf-8")
    m = re.search(
        r'<script type="application/json" id="deckData">(.*?)</script>',
        html, re.S,
    )
    assert m, "deckData block not found"
    return json.loads(m.group(1))


def test_deck_data_valid_and_version_bumped():
    d = _deck_data()
    assert d["meta"]["version"] == APP_VERSION
    assert d["meta"]["updated"] == "2026-12-31"
    assert d["meta"]["docVersion"] == "3.2"
    assert [c["v"] for c in d["changelog"]][:27] == [
        APP_VERSION, "v8.7.3", "v8.7.2", "v8.7.1", "v8.7.0", "v8.6.8", "v8.6.5", "v8.6.1", "v8.6.0", "v8.5.2", "v8.5.1", "v8.5.0", "v8.4.8", "v8.4.7", "v8.4.6",
        "v8.4.5", "v8.4.4", "v8.4.2", "v8.4.1", "v8.4", "v8.3.2", "v8.3.1",
        "v8.3.0", "v8.2.5", "v8.2.4", "v8.2.3", "v8.2.2",
    ]
    current_manual, _changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    assert f"TraceLab {APP_VERSION}" in current_manual
    assert "v8.0.0" not in current_manual.lower()


def test_v832_changelog_covers_mf4_shared_axis():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.3.2"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "公共时间轴", "最后值", "时间回退", "时间范围", "端点填充",
        "没有重叠", "采样点", "t / time",
    ):
        assert keyword in description


def test_v831_changelog_covers_pinned_header_alignment():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.3.1"
    )
    description = " ".join(entry["items"])
    for keyword in ("固定读数", "数值", "完整", "纵向居中", "关闭项目", "另存为", "保留空项目"):
        assert keyword in description


def test_v830_changelog_covers_pin_view_isolation_and_schema():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.3.0"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "固定游标", "共轴", "滤波", "图表外观", "View",
        "工程格式", "v4", "载入顺序",
    ):
        assert keyword in description


def test_v820_changelog_covers_stability_closure():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.2.0"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "WinWert", "公式", "窗口", "每条曲线", "横坐标", "纵坐标",
        "24 个", "原始记录", "当前聚焦的时域 View", "UltraView", "智能排版",
        "紧凑排列", "按原图比例", "适应内容", "保存重开",
    ):
        assert keyword in description


def test_v823_changelog_covers_batch_range_preset_and_zfd():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.2.3"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "分析方法", "下一步引导", "待启用草稿", "调整基准",
        "完整读取", "禁用并保留", "坐标刻度",
    ):
        assert description.count(keyword) == 1, keyword


def test_v821_changelog_covers_each_visible_interaction_once():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.2.1"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "游标显示设置", "View 色标关闭", "标准快捷键", "Esc 分层", "⋯ 常驻",
        "未保存更改", "WWT 初始视图",
    ):
        assert description.count(keyword) == 1, keyword


def test_v800_changelog_covers_ultraview_workspace_and_restore():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.0.0"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "UltraView", "多个 Board", "12 列自由网格", "minimap", "PNG",
        "不会静默补算", "工程保存", "所有带来源的分析 View", "BLF / ASC",
    ):
        assert keyword in description


def test_v810_changelog_covers_ultraview_authoring_and_persistence():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.1.0"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "便笺", "文本", "图形", "画笔", "激光笔", "框选", "成组移动",
        "撤销", "重做", "视口", "minimap", "保存", "Windows",
    ):
        assert keyword in description


def test_manual_load_slide_mentions_recent_open_menu():
    data = _deck_data()
    load = next(slide for slide in data["slides"] if slide.get("id") == "load")
    text = json.dumps(load, ensure_ascii=False)
    assert "旁边箭头" in text
    assert "最近打开" in text
    assert "10" in text and "40" in text
    assert "搜索" in text
    preset = next(slide for slide in data["slides"] if slide.get("id") == "preset")
    preset_text = json.dumps(preset, ensure_ascii=False)
    assert "单位" in preset_text
    assert "荐" in preset_text
    assert "不做推荐" in preset_text


def test_manual_splits_detailed_wwt_guidance_from_the_load_slide():
    data = _deck_data()
    load = next(slide for slide in data["slides"] if slide.get("id") == "load")
    wwt = next(slide for slide in data["slides"] if slide.get("id") == "wwt-workflow")
    assert len(" ".join(load["blocks"][0]["right"][0]["paras"])) < 500
    wwt_copy = json.dumps(wwt, ensure_ascii=False)
    for keyword in ("普通时域 View", "查看全部 / Home", "原始记录", "未生成"):
        assert keyword in wwt_copy


def test_manual_uses_user_facing_language_for_current_workflows():
    current_manual, _changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    for stale_copy in (
        "连成一条龙",
        "照着选就对，不用懂原理",
        "拖动不卡",
        "common 要求",
        "available_per_source",
    ):
        assert stale_copy not in current_manual
    assert "所有来源共有" in current_manual
    assert "按来源可用" in current_manual


def test_v801_changelog_covers_ultraview_and_time_domain_workflow():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v8.0.1"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "自由网格导出", "竖直居中", "抓图比例", "右键拖动", "左键拖动", "框选",
        "拖到绘图区", "X 带", "拖动文件或通道", "分屏", "叠加", "顺序排列",
    ):
        assert keyword in description


def test_v799_changelog_covers_view_all_tick_density_and_wwt():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.9"
    )
    description = " ".join(entry["items"])
    for keyword in ("查看全部", "密", "WinWert", "进度", "操作速查"):
        assert keyword in description


def test_v798_changelog_covers_source_isolation_and_follow_menu():
    entry = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.8"
    )
    description = " ".join(entry["items"])
    for keyword in (
        "文件范围", "文件范围跟随", "新建 View", "填充空 View", "分析 View", "拖拽导入",
    ):
        assert keyword in description


def test_v797_changelog_covers_control_surface_and_frf_markup():
    current = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.7"
    )
    description = " ".join(current["items"])
    for keyword in (
        "当前 View", "Δf / ΔY", "真实 Hz", "标注", "使用选定时间范围",
    ):
        assert keyword in description


def test_v796_changelog_covers_frf_system_identification_and_batch_output():
    current = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.6"
    )
    description = " ".join(current["items"])
    for keyword in (
        "频响（FRF）系统辨识", "H1 / H2", "相干度", "批处理", "CSV、PNG 和 manifest",
    ):
        assert keyword in description


def test_v795_changelog_covers_hdf_view_scope_and_ink_budget():
    current = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.5"
    )
    description = " ".join(current["items"])
    for keyword in ("HDF", "完整通道名", "当前 View", "墨水量", "7px"):
        assert keyword in description


def test_v794_changelog_covers_order_time_grid_and_slice_warnings():
    current = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.4"
    )
    description = " ".join(current["items"])
    for keyword in (
        "时间轴", "10.000", "切片", "时间分辨率",
    ):
        assert keyword in description


def test_v793_changelog_covers_batch_rpm_pairing_and_slice_highlights():
    current = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.3"
    )
    description = " ".join(current["items"])
    for keyword in ("批处理", "RPM", "切片"):
        assert keyword in description


def test_v791_changelog_covers_batch_custom_x():
    current = next(
        entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9.1"
    )
    description = " ".join(current["items"])
    for keyword in ("批处理", "自定义横轴"):
        assert keyword in description


def test_v79_changelog_covers_interaction_budget_fixes():
    v79 = next(entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.9")
    description = " ".join(v79["items"])
    for keyword in ("Ctrl / Shift", "100 ms"):
        assert keyword in description


def test_v78_changelog_covers_channel_configuration_system():
    v78 = next(entry for entry in _deck_data()["changelog"] if entry["v"] == "v7.8")
    description = " ".join(v78["items"])
    for keyword in ("通道配置", "保存更改", "JSON 导入 / 导出", "保留、替换或跳过"):
        assert keyword in description


def test_changelog_omits_mechanical_version_and_package_sync_items():
    forbidden = (
        "软件版本更新至",
        "当前版本标识",
        "Windows 完整包与仅分析功能的轻量包默认名称同步",
    )
    for entry in _deck_data()["changelog"]:
        for item in entry["items"]:
            assert not any(text in item for text in forbidden), (
                f"{entry['v']} contains mechanical release metadata: {item}"
            )


def test_changelog_is_one_complete_page_at_the_end():
    data = _deck_data()
    pages = [s for s in data["slides"]
             if any(b["type"] == "changelog" for b in s.get("blocks", []))]
    assert len(pages) == 1
    assert data["slides"][-1] is pages[0]
    block = next(b for b in pages[0]["blocks"] if b["type"] == "changelog")
    assert block["start"] == 0
    assert "end" not in block  # New releases remain visible without a second edit.


def test_manual_slide_copy_stays_within_the_fixed_page():
    """Slides are a fixed 1920x1080 stage: extra copy paints over the footer.

    Split a topic onto its own slide instead of raising these budgets.
    """
    def visible(html):
        return len(re.sub(r"<[^>]+>", "", html))

    def blocks(items):
        for block in items:
            yield block
            yield from blocks(block.get("left", []))
            yield from blocks(block.get("right", []))

    for slide in _deck_data()["slides"]:
        for block in blocks(slide.get("blocks", [])):
            if block["type"] == "cards":
                limit = 130 if block.get("cols", 3) == 2 else 90
                for item in block["items"]:
                    assert visible(item["p"]) <= limit, (slide["id"], item["h"])
            elif block["type"] == "card":
                assert sum(map(visible, block["paras"])) <= 330, (slide["id"], block["h"])
            elif block["type"] == "raw":
                assert visible(block["html"]) <= 90, slide["id"]


def test_manual_has_filter_slide():
    d = _deck_data()
    assert any(s.get("id") == "filter" for s in d["slides"])


def test_manual_covers_new_features():
    html = MANUAL.read_text(encoding="utf-8")
    for kw in ["滤波", "低通", "高通", "带通", "带阻", ".blf", "DBC",
               "GPU", "框选", "A 计权", "采样率", ".wwt", ".zfd", ".mat"]:
        assert kw in html, f"manual missing: {kw}"


def test_manual_zfd_copy_fails_closed_instead_of_estimating_fs():
    current, _changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    assert "时基无效或不完整则明确失败" in current
    assert "请在源软件核对并重新导出" in current
    assert "时基无效时会明确标记采样率为估算值" not in current


def test_manual_uses_current_real_ui_assets():
    from PyQt5.QtGui import QImage

    html = MANUAL.read_text(encoding="utf-8")
    for name in ("time-panel.webp", "imports-panel.webp"):
        asset = HELP / "assets" / name
        image = QImage(str(asset))
        assert not image.isNull(), name
        assert image.width() >= 1640 and image.height() >= 1010
        assert f"assets/{name}" in html


def test_local_help_image_references_decode():
    from PyQt5.QtGui import QImage

    for page in (*HELP.glob("*.html"), PUBLISHED_GUIDE):
        for reference in re.findall(r'<img\b[^>]*\bsrc=[\"\']([^\"\']+)', page.read_text()):
            if reference.startswith(("https://", "http://", "data:")):
                continue
            asset = page.parent / reference
            assert asset.is_file(), (page.name, reference)
            assert not QImage(str(asset)).isNull(), (page.name, reference)


def test_published_guide_tracks_v821_and_real_ui_assets():
    html = PUBLISHED_GUIDE.read_text(encoding="utf-8")
    assert f"TraceLab {APP_VERSION}" in html
    for name in ("WWT", "ZFD", "MAT", "time-panel.webp", "imports-panel.webp"):
        assert name in html
    assert "matplotlib" not in html
    assert "关闭项目" in html
    assert "另存为" in html
    assert "解除" in html


def test_live_time_domain_view_cap_is_24_not_12():
    """Current-product time-domain copy is 24 Views; v7.6 changelog stays 12."""
    current_manual, changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    assert "最多新建 24 个 View" in current_manual
    assert "最多新建 12 个 View" not in current_manual
    assert "独立 Board" not in current_manual
    assert "普通时域 View" in current_manual
    assert "原生范围" not in current_manual
    assert "查看全部 / Home 回到当前数据范围" in current_manual
    assert "时域工作区扩容至 <b>12 个 View</b>" in changelog

    time_guide = (HELP / "time-domain-guide.html").read_text(encoding="utf-8")
    assert "最多 24 个" in time_guide
    assert "最多可建 24 个 View" in time_guide
    assert "最多 12 个" not in time_guide
    assert "最多可建 12 个 View" not in time_guide

    published = PUBLISHED_GUIDE.read_text(encoding="utf-8")
    assert "最多 24 个时域 View" in published
    assert "最多 12 个时域 View" not in published
    assert "独立 Board" not in published
    assert "普通时域 View" in published
    assert "查看全部 / Home 回到当前数据范围" in published


def test_wwt_record_tree_copy_matches_left_tree_control_surface():
    """Live help/guide copy follows the left-tree record control surface."""
    current_manual, changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    time_guide = (HELP / "time-domain-guide.html").read_text(encoding="utf-8")
    published = PUBLISHED_GUIDE.read_text(encoding="utf-8")
    for text in (current_manual, time_guide, published):
        assert "所属文件下的 WinWert 原始记录" in text
        assert "未生成" in text
        assert "时域 Inspector 列出 WinWert" not in text
        assert "右侧 Inspector 列出" not in text
        assert "RecordCurveList" not in text
        assert "set_record_curves" not in text
    assert "同步消失" in current_manual
    assert "同步消失" in time_guide
    assert "同步消失" in published
    assert "原始辅助线" in time_guide
    assert "不等于整个文件导入失败" in current_manual
    assert "所属文件下的 WinWert 原始记录" not in changelog


def test_help_has_no_developer_jargon():
    banned = ["pyqtgraph", "matplotlib", "scipy", "QWidget", "PyQt5"]
    for f in HELP.glob("*.html"):
        text = f.read_text(encoding="utf-8").lower()
        for b in banned:
            # FRF names the user-visible NumPy-only/SciPy parity boundary; every
            # other help page keeps the existing no-developer-jargon ratchet.
            if f == FRF_GUIDE and b.lower() == "scipy":
                continue
            assert b.lower() not in text, f"{f.name} contains dev jargon: {b}"


def test_panel_guides_cover_new_topics():
    checks = {
        "time-domain-guide.html": ["滤波", "框选", "Shift", "原始辅助线", "游标显示设置", "按 P 可固定读数", "色标", "⋯", "缩小到有效段或选择有效段"],
        "fft-guide.html": ["A 计权", "查看全部", "游标显示设置", "按 P 可固定当前读数", "色标", "⋯"],
        "ffttime-guide.html": ["A 计权", "游标显示设置", "色标", "⋯"],
        "order-analysis-guide.html": ["加权", "采样率", "游标显示设置", "色标", "⋯"],
    }
    for fname, kws in checks.items():
        text = (HELP / fname).read_text(encoding="utf-8")
        assert f"TraceLab {APP_VERSION}" in text
        for kw in kws:
            assert kw in text, f"{fname} missing: {kw}"


def test_frf_guide_is_mapped_and_covers_frozen_frf_contract():
    from mf4_analyzer.help import guide_path

    assert guide_path("frf") == FRF_GUIDE
    assert FRF_GUIDE.is_file()
    text = FRF_GUIDE.read_text(encoding="utf-8")
    assert f"TraceLab {APP_VERSION}" in text
    for keyword in (
        "H1", "H2", "coherence", "窗长", "重叠", "df", "段数",
        "20log10", "1 ratio-unit", "output/input", "同轴直接计算",
        "对齐后计算", "同原点", "整数比", "不插值", "只给出计划",
        "NumPy-only", "SciPy", "custom-X", "common",
        "available_per_source", "frequency_hz", "pxy_imag",
        "默认关闭", "2–9", "双游标", "Δf", "按 P 固定同一频率", "保留，不做自动补偿",
    ):
        assert keyword in text, f"FRF guide missing: {keyword}"
    assert "先复用同一签名" in text
    assert "没有时才新建" in text
    assert "指定范围" in text
    assert "全时段" in text
    assert "使用选定时间范围" not in text
    assert "取时域范围" not in text
    # D8: jitter path is auto-rebuild, not a hard block label.
    assert '>自动重建</div>' in text
    assert "数据被阻断" not in text
    assert "严格同时间轴" not in text
    assert "已经默认对齐" not in text
    assert "任意分数" not in text
    assert "不表示数值已经合格" in text


def test_manual_names_replay_segment_limit():
    text = MANUAL.read_text(encoding="utf-8")
    assert "局部段号" in text
    assert "不能合并回放" in text
    assert "先选段" in text
    assert "严格同时间轴" not in text
    assert "所有导入已默认" not in text


def test_ultraview_guide_is_mapped_and_covers_readonly_board_contract():
    from mf4_analyzer.help import guide_path

    path = HELP / "ultraview-guide.html"
    assert guide_path("ultraview") == path
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert f"TraceLab {APP_VERSION}" in text
    for keyword in (
        "只读", "不计算", "View 库", "托盘", "加入总览",
        "打开原 View", "PNG", "缺", "孤儿", ".tlproj",
        "五个分析工作区", "不是第六种算法", "2×2", "3×2",
        "Esc", "复制高清图", "原始清晰度", "4×", "UltraView（总览）", "View 栏最右侧 UltraView",
        "Board", "自由网格", "12 列", "24 张", "Option+Shift", "Ctrl+Shift+Z",
        "minimap", "直接拖卡片", "框选", "替换环",
        "Ctrl+滚轮", "适应", "25%", "300%", "减少留白", "双击",
        "标题卡", "类型标签", "完整 ghost",
        "点行切换", "拖拽排序", "行尾复制",
        "一键更新源",
        "基准网格", "导出标尺", "四向平移", "自动适应", "切换 Board", "适应内容",
        "临时聚焦", "不删除源 View", "200", "Ctrl/Cmd+Z",
        "常驻可关", "当前工程的所有 Board", "保存项目后保留",
        "schema 4", "schema 5", "24 列微格", "智能排版", "紧凑排列", "空白处右击", "右键按住", "左键按住空白框选",
        "锁定", "保存重开不重排", "预览分辨率较低",
        "连续放置", "整框", "连接线", "自由摆放", "未放置", "格式条",
        "折线箭头", "拖动视口框", "对齐线",
        "V / N / T / S / P", "仍会渲染",
    ):
        assert keyword in text, f"UltraView guide missing: {keyword}"
    for banned in (
        "PDF", "SVG", "sidecar", "live card", "后台补图",
        "工具栏「总览」", "顶栏「总览」", "顶部「总览」",
        "Alt+拖", "Option 拖动位置",
        "隐藏来源条", "约 60%", "约 40% 只留标题", "碰撞会提示",
        "逻辑画布固定", "默认适应视口", "铺满视口", "12 列受控",
        "尚未提供", "Coming Soon",
        "自动排版", "底部托盘", "3 个笔触预设", "纵向画笔", "不进作者属性栏", "套索",
    ):
        assert banned not in text, f"UltraView guide leaked P1 copy: {banned}"


def test_manual_cover_lists_all_analysis_modes_and_quiet_credit():
    html = MANUAL.read_text(encoding="utf-8")
    from mf4_analyzer.app_meta import APP_CREDIT

    assert _deck_data()["meta"]["credit"] == APP_CREDIT
    assert "m.credit ? ` · ${m.credit}` : ''" in html
    for row in (
        ("看波形", "时域"),
        ("看频率成分", "FFT"),
        ("看频率随时间", "时频"),
        ("看输入到输出", "频响"),
        ("看转速相关振动", "阶次"),
        ("实时录数据", "采集"),
    ):
        label, mode = row
        assert f"<span>{label}</span><b>{mode}</b>" in html, f"cover missing {mode}"


def test_main_manual_and_published_guide_name_the_five_modes_and_frf():
    for guide in (MANUAL, PUBLISHED_GUIDE):
        text = guide.read_text(encoding="utf-8")
        for label in ("时域", "频谱", "时频", "频响", "阶次", "FRF"):
            assert label in text, f"{guide.name} missing: {label}"


def test_published_guide_covers_ultraview_four_actions():
    text = PUBLISHED_GUIDE.read_text(encoding="utf-8")
    for keyword in (
        "UltraView", "智能排版", "紧凑排列", "按原图比例", "适应内容",
        "锁定", "解锁", "撤销", "重开不会再自动重排",
    ):
        assert keyword in text, f"published guide missing: {keyword}"
    assert "自动排版" not in text


def test_published_guide_removes_hidden_controls_and_explains_frf_range():
    text = PUBLISHED_GUIDE.read_text(encoding="utf-8")
    assert "去均值" not in text
    assert "取时域范围" not in text
    assert "全时段 | 指定范围" in text
    assert "使用选定时间范围" not in text


def test_cheat_sheet_matches_runtime_desktop_shortcuts():
    cheat = next(slide for slide in _deck_data()["slides"] if slide.get("id") == "cheat")
    blob = json.dumps(cheat, ensure_ascii=False)
    for phrase in (
        "Alt+Left",
        "Alt+Right",
        "视角后退",
        "Ctrl/Cmd+Z 保留给编辑撤销",
        "Esc 先清空搜索",
        "有未保存更改时可保存、不保存或取消",
        "Enter / Space",
        "F2",
        "Alt+Up/Down",
    ):
        assert phrase in blob, f"cheat sheet missing {phrase!r}"
    assert "固定当前读数" in blob
    assert "Board 与标注里仍是画笔" in blob
    project = [slide for slide in _deck_data()["slides"]
               if slide.get("id") in {"project", "project-close"}]
    project_blob = json.dumps(project, ensure_ascii=False)
    assert "有未保存更改时可保存、不保存或取消" in project_blob
    assert "关闭项目" in project_blob
    assert "另存为" in project_blob
    assert "解除保存路径" in project_blob
    assert "固定读数" in project_blob
    assert "全局撤销栈" not in project_blob


def test_current_analysis_help_explains_time_range_draft_rules():
    current_manual, _changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    for phrase in ("指定范围", "全时段", "只查看", "点计算"):
        assert phrase in current_manual, phrase
    assert "使用选定时间范围" not in current_manual
    assert "待启用" not in current_manual
    assert "未勾选时用全时段" not in current_manual
    assert "未勾选用全时段" not in current_manual
    assert "圈定要分析的时间段" not in current_manual
    assert "圈定分析时间段" not in current_manual
    for fname in (
        "fft-guide.html",
        "ffttime-guide.html",
        "order-analysis-guide.html",
        "frf-guide.html",
    ):
        text = (HELP / fname).read_text(encoding="utf-8")
        for phrase in ("全时段", "指定范围", "只查看"):
            assert phrase in text, f"{fname} missing: {phrase}"
        assert "使用选定时间范围" not in text, fname
        assert "待启用" not in text, fname


def test_ultraview_p3_surfaces_drop_alt_drag_copy():
    """UV-P3-A15: product hints / quickref / help must not keep Alt+拖."""
    root = Path(__file__).resolve().parents[1]
    surfaces = [
        root / "mf4_analyzer" / "ui" / "hints.py",
        root / "mf4_analyzer" / "ui" / "quickref.py",
        HELP / "ultraview-guide.html",
    ]
    banned = ("Alt+拖", "Option 拖动位置", "Option 拖动、")
    for path in surfaces:
        text = path.read_text(encoding="utf-8")
        for phrase in banned:
            assert phrase not in text, f"{path.name} still has {phrase!r}"


def test_help_documents_chart_pin_not_heatmap_or_board_pen():
    time_guide = (HELP / "time-domain-guide.html").read_text(encoding="utf-8")
    fft_guide = (HELP / "fft-guide.html").read_text(encoding="utf-8")
    frf_guide = FRF_GUIDE.read_text(encoding="utf-8")
    ffttime = (HELP / "ffttime-guide.html").read_text(encoding="utf-8")
    order = (HELP / "order-analysis-guide.html").read_text(encoding="utf-8")
    ultraview = (HELP / "ultraview-guide.html").read_text(encoding="utf-8")
    current_manual, _changelog = MANUAL.read_text(encoding="utf-8").split(
        '  "changelog": [', 1,
    )
    published = PUBLISHED_GUIDE.read_text(encoding="utf-8")

    assert "按 P 可固定读数" in time_guide
    assert "不必先点" in time_guide
    assert "关游标不隐藏已固定" in time_guide
    assert "按 P 可固定当前读数" in fft_guide
    assert "按 P 固定同一频率" in frf_guide
    assert "关游标不隐藏已固定" in frf_guide
    assert "按 P 可固定" not in ffttime
    assert "按 P 可固定" not in order
    assert "固定当前读数" in current_manual
    assert "Board 与标注里仍是画笔" in current_manual
    assert "固定读数" in current_manual
    assert "P 固定读数" in published
    assert "不必先点击" in published
    assert "Board 与图片标注里 P 仍是画笔" in published
    assert "已固定面板" in published
    assert "按 P 可固定" not in ultraview
    assert "P</b> 打开画笔面板" in ultraview


def test_import_resource_options_are_documented_apart_from_timeout():
    root = Path(__file__).resolve().parents[1]
    hints = (root / "mf4_analyzer" / "ui" / "hints.py").read_text(encoding="utf-8")
    quickref = (root / "mf4_analyzer" / "ui" / "quickref.py").read_text(encoding="utf-8")
    manual = MANUAL.read_text(encoding="utf-8")
    current_manual, changelog = manual.split('  "changelog": [', 1)
    guide = PUBLISHED_GUIDE.read_text(encoding="utf-8")
    phrase = "重新检查后仍可能无法导入"
    assert "只加倍时限" in hints
    assert "查看详情" in hints
    for name, blob in (
        ("quickref", quickref),
        ("manual", current_manual),
        ("user-guide", guide),
    ):
        assert phrase not in blob, name
        assert "延长并重试" in blob, name
    for blob in (quickref, current_manual, guide):
        assert "重新检查并重试" not in blob
        assert "开启多采样率并重试" in blob
        assert "查看详情" in blob and "复制诊断" in blob
    entry = next(item for item in _deck_data()["changelog"] if item["v"] == "v8.4.8")
    assert entry["items"][0] == (
        "文件解析改到独立进程。MF4 读坏、超时或超出内存预算时主窗口还在："
        "可以取消，也可以延长时限后重试；过大的导入会在开始分配前拒绝，并说明原因。"
    )
    assert phrase not in entry["items"][0]
    assert "图1已经" not in current_manual
    assert "已经可以打开" not in current_manual
