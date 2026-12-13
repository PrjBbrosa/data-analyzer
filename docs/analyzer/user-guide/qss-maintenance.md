# TraceLab QSS 维护

应用以 [`qss_source.py`](../../../mf4_analyzer/ui_kit/qss_source.py) 的显式顺序拼接 `ui_kit/resources/qss/` 下的 UTF-8 分片。编辑源文件后，重新启动 Analyzer 或 Cockpit 即可预览。

1. 查控件时运行 `PYTHONPATH=. .venv/bin/python scripts/inspect_qss.py fileRowImportDetails`。也可以传入引号括起的选择器或主题键，例如 `CONTROL_ACCENT`。输出给出加载序号、分片行号、状态和值的定义。Python 引用用于定位，动态拼接和 Qt 的实际匹配需要结合运行界面确认。
2. 新增状态时，在所属分片内补齐同一控件的交互规则。逗号分隔的每个选择器都要带所属域的 objectName、类或专属属性。控件属性变化时沿用现有的样式刷新方法。检查菜单、下拉或步进器时同时看子控件、边框和圆角。
3. 修改颜色时，功能专属值放在所属主题组或独立色板。Precision Light 的值在 `themes/precision_light.py` 和各功能色组，石墨的对应值在 `themes/graphite.py`。消费者统一从 `themes/active.py` 或现有语义接口取值。HEX 和 RGBA 各有独立的组，UltraView 分析色与曲线色继续走数据色映射。布局尺寸留在 QSS 或现有尺寸契约。改共用键前用查询命令查 QSS、手绘和图标的消费者。
4. 新增分片时，在 `resources/qss/` 的相应目录创建文件并登记 `QSS_MANIFEST`，保留完整注释、规则、状态组和结尾换行。需要后生效的规则在清单处说明依赖。运行 `.venv/bin/python mf4_analyzer/ui_kit/qss_source.py` 核对资源清单。
5. 用项目的 `scripts/select_test_gate.py` 查看改动对应的整表和组件测试。用 `QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python scripts/capture_qss_offscreen_baseline.py --output-dir .state/qss-preview` 保存预览。菜单箭头和原生子控件另用 Cocoa 下的 `scripts/probe_ui_chrome.py` 核对。

主窗底栏「设置」保存 `appearance/theme`，Analyzer 和独立 Cockpit 在导入 GUI 前读取。重启前进程仍使用启动时绑定的主题。视觉探针可以显式设置 `TRACELAB_THEME=precision_light` 或 `TRACELAB_THEME=graphite`，有效值优先于已存偏好。

新增或改色后核对主题键集、QSS 和 Python 字面色棘轮、对比度以及只读图标资源。用 `scripts/probe_theme_coverage.py` 重放真实场景，Cocoa 运行加 `--cocoa`。浅色整表哈希和已有截图仍是回归基准，设置入口按自身区域验收。
