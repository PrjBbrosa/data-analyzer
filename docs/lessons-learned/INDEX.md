# Lessons Learned Index

This index routes Codex to a small set of relevant lessons. Do not read every
lesson by default.

## Active Lessons

| Lesson | Trigger | Checks |
| --- | --- | --- |
| [场景收到了按下，就必须也收到松开](consumed-release-leaves-scene-press.md) | 在画布视口的 `eventFilter` 里吃掉鼠标按下或松开；加标注后第一次拖动会跳。 | `pytest tests/ui/test_canvas_contract.py -k remark` |
| [转发鼠标事件时全局坐标也要一起平移](pyqt-ui-forwarded-mouse-needs-global-position.md) | 把鼠标事件转给 QGraphicsView 里另一个位置的图元。 | `pytest tests/ui/test_time_subplot_axis_band.py` |
| [整数百分数字段不能靠「大于 1」猜单位](percent-field-needs-its-own-conversion.md) | 新增或修改百分数输入框，或让百分数和比例共用换算。 | `pytest tests/ui/test_fft_short_signal_feedback.py tests/test_guideline_hardening_task9_defaults.py` |
| [首尾错开的通道按共同时段计算](common-period-instead-of-refusal.md) | 给异步采样的通道配对加覆盖检查，或给多个通道填默认时间范围。 | `pytest tests/test_common_time_span.py tests/ui/test_order_common_period.py tests/ui/test_default_range_common_period.py` |
| [批处理判断通道时间轴要用通道级判据](channel-clock-predicate-shared-by-batch.md) | 新增带独立时间轴的派生通道，或在批处理里按行号配对通道。 | `pytest tests/test_batch_source_integration.py -k "shift or overlap"` |
| [导入附带的显示信息要覆盖所有已发布通道](import-display-metadata-covers-published-channels.md) | 给导入结果增加按通道的附加信息，且父进程会校验它。 | `pytest tests/test_mf4_source_transport.py tests/test_mf4_source_labels.py` |
| [裸 QWidget 样式会盖住浮层里的容器](qss-bare-qwidget-rule-paints-plain-containers.md) | 浮层或卡片里出现成条的底色块；只在深色主题出现；给普通 `QWidget` 容器设了 `WA_StyledBackground False` 却没用。 | `pytest tests/ui/test_quickref_theme.py` |
| [MF4 共轴保留原始值](import-mf4-shared-axis-keeps-raw-values.md) | 改多时钟共轴对齐、参考轴选择、重复时间戳或公共轴统计。 | `pytest tests/test_shared_axis_alignment.py tests/test_mf4_loader.py` |
| [Codex Review Report Contract](codex-review-report-contract.md) | Review-only code/plan/spec/commit reports with citations or fixed verdicts. | `git show`, `rg -n`, `nl -ba`, report heading check |
| [Codex Plan And Spec Literal Evidence](codex-plan-spec-literal-evidence.md) | Plan/spec rev verification, checklists, proceed/no-go reviews. | Full-artifact read, retired-identifier grep, checklist pass |
| [Codex Runtime Verification Entrypoints](codex-runtime-verification-entrypoints.md) | Running pytest, Qt/offscreen checks, Matplotlib-backed validation. | `.venv/bin/python -m pytest`, `TMPDIR=/tmp`, `MPLCONFIGDIR=/tmp` |
| [Codex Order Batch Boundaries](codex-order-batch-boundaries.md) | Order-analysis, batch runner, batch presets, current/free config flows. | Grep canonical FFT helpers and GUI-free `BatchRunner`; focused tests |
| [Codex FFT Time Review Shields](codex-fft-time-review-shields.md) | FFT-vs-Time wiring, cache/worker/export, validation reports. | Grep signal plumbing, cache keys, `SpectrogramResult`; reconcile fresh tests |
| [Codex Performance And UI Audit Flow](codex-performance-ui-audit-flow.md) | Performance research before edits; read-only UI audits. | Report-first flow; grep toast/modal paths and related tests |
| [Codex Order Canvas Wave Review](codex-order-canvas-wave-review.md) | Order-canvas wave reviews, stale-generation tests, strict scope. | `git status`, `git diff`, `git show HEAD:<file>`, scoped pytest |
| [Codex Publish Flow Lightweight](codex-publish-flow-lightweight.md) | Publish already-local changes: commit, push, open/write PR. | Bounded git status/diff/checks; no audit-style exploration |
| [Codex Lessons System Maintenance](codex-lessons-system-maintenance.md) | Codex lessons system changes, hook tuning, master-kit sync, or `scripts/lessons/*` edits. | `scripts/lessons/check.py --doctor --verbose` |
| [Confirmed Issue List Means Remaining Scope](codex-confirmed-issue-list-means-remaining-scope.md) | Numbered issue follow-ups where the user approves some items and asks a design question about another. | `git status --short`, `git diff --stat`, explicit checklist |
| [Chart Toolbar Label Order](pyqt-ui/2026-05-12-chart-toolbar-label-order.md) | Chart toolbar layout, Matplotlib locLabel, in-toolbar hint text, or per-card controls. | `tests/ui/test_chart_stack.py` |
| [Matplotlib Resize And Modal Nav State](pyqt-ui/2026-05-13-matplotlib-resize-and-modal-nav-state.md) | Touching Matplotlib-backed PyQt canvases, splitter/inspector resize behavior, chart-options double-click flows, or chart toolbar navigation actions. | See lesson |
| [Codex Analyzer Doc Routing](codex-analyzer-doc-routing.md) | Creating, moving, or referencing analyzer-facing documentation and review artifacts. | See lesson |
| [Acquisition Validation Evidence Gates](codex-acquisition-validation-evidence-gates.md) | Acquisition validation docs, preflight/regression tooling, smoke runners, or P0 probe evidence. | See lesson |
| [Acquisition Threshold Defaults Use Current Values](codex-acquisition-threshold-defaults-use-current-values.md) | Acquisition Cockpit editable thresholds, settings auto-load, `SessionConfig` defaults, health helper defaults, or preflight UI defaults. | See lesson |
| [Visual Parity Requires Rendered Screenshot](codex-visual-parity-rendered-screenshot.md) | Touching PyQt visual parity, QSS, toolbar controls, compact chips, or a UI implementation that is supposed to match an HTML prototype or screenshot. | See lesson |
| [Codex MF4 Source Path Alias Dedupe](codex-mf4-source-path-alias-dedupe.md) | Touching MF4 channel enumeration, analyzer channel lists, batch MF4 | See lesson |
| [Windows Native Imports Need Isolated Probe](codex-windows-native-import-guard.md) | Touching Windows acquisition backends, Cockpit startup/import paths, or optional native dependencies such as `pya2l`, `pyxcp`, or Vector `python-can`. | See lesson |
| [Phantom API Surface Guards](codex-phantom-api-surface-guards.md) | Mocking external library surfaces for acquisition probes or optional native dependencies. | Structured fakes/autospec; focused Vector probe tests |
| [Owned Backend Invalidation](codex-owned-backend-invalidation.md) | Touching Acquisition Cockpit backend swapping, transport/A2L settings, | See lesson |
| [PyQt Channel Universe Refresh](pyqt-channel-universe-refresh.md) | Touching file load/close, channel editor application, or live channel selectors. | See lesson |
| [Custom X Axis Keeps Time Range Filtering](pyqt-ui/2026-05-26-custom-x-time-range-filter.md) | Touching `plot_time`, Inspector range controls, custom X-axis channel | See lesson |
| [TimeDomain State Preservation](pyqt-ui/2026-05-26-timedomain-state-preservation.md) | Touching TimeDomain replots, channel selection/editing, plot mode | See lesson |
| [Overlay Selection Drops Pan](pyqt-ui/2026-05-27-overlay-selection-drops-pan.md) | Click-to-enter / click-to-exit gestures on a matplotlib canvas while the nav toolbar is in pan/zoom. | `tests/ui/test_chart_stack.py` |
| [Pyqtgraph Subplot Layout Settle](codex-pg-subplot-layout-settle.md) | Load when changing pyqtgraph TimeDomain subplot axes, grid, tick | See lesson |
| [Markup Group Child Normalization](codex-markup-group-child-normalization.md) | Markup editor scene traversal, selection, copy/paste, crop, or undo with grouped annotations | `tests/ui/test_markup_editor.py` |
| [Rounded Qt Popups Need Translucent Shell](codex-rounded-qt-popups-need-translucent-shell.md) | Rounded Qt popup/menu/popover shells or QSS `border-radius` surfaces. | See lesson |
| [HiDPI Pixmaps And Blocked Axis Sync](codex-hidpi-pixmap-and-axisitem-sync.md) | Copy/edit chart pixmaps or signal-blocked pyqtgraph X range sync. | See lesson |
| [Codex Hooks Use Windows Python Entrypoint](codex-hooks-use-windows-python-entrypoint.md) | Editing Codex hook configuration or diagnosing repeated hook failures | See lesson |
| [Pyqtgraph TimeDomain Frame And Dense Spacing](codex-pg-timedomain-frame-and-spacing.md) | Touching pyqtgraph TimeDomain PlotItem/ViewBox frame styling, | See lesson |
| [Rounded Child Widgets Need Pixel Corner Check](codex-rounded-child-widgets-need-pixel-corner-check.md) | Load when changing child-widget floating pills, hover cards, chart | See lesson |
| [Lazy Parser Import Boundaries](codex-lazy-parser-import-boundaries.md) | Touching A2L parsing, acquisition measurement summaries, or modules | See lesson |
| [Qt Checkbox Doubleclick Hit Region](codex-qt-checkbox-doubleclick-hit-region.md) | Load when custom PyQt item-view checkbox hit handling is changed, | See lesson |
| [Codex Qt Rounded Popup Chrome](codex-qt-rounded-popup-chrome.md) | Changing rounded popup/dropdown/menu styling or adding a new `QMenu`, | See lesson |
| [Qt Checkbox Press Release Toggle](codex-qt-checkbox-press-release-toggle.md) | Changing custom PyQt item-view checkbox hit handling, especially | See lesson |
| [Overlay Graticule And Wheel Contract](codex-overlay-graticule-wheel-contract.md) | Work touching TimeDomain pyqtgraph overlay-mode grid lines, per-channel | See lesson |
| [延后执行的“跟随图面”要绑定发起它的 View](view-deferred-follow-bound-to-origin.md) | 用 0 ms 计时器把图面范围写回参数栏或 View。 | `pytest tests/ui/test_time_overview_linkage.py -k pending_follow` |
| [Cursor Pill View Apply](codex-cursor-pill-view-apply.md) | Touching view-tab apply/render paths, cursor mode restoration, or split-pane cursor pill routing. | See lesson |
| [Timedomain New Channel Y-Fit After Restore](codex-timedomain-new-channel-yfit-after-restore.md) | Touching timedomain channel-selection replots, ViewState | See lesson |
| [Pyqtgraph Heatmap Split Layout Alignment](codex-pg-heatmap-split-layout-alignment.md) | Touching Analysis split panes for Order or FFT-vs-Time heatmaps, | See lesson |
| [Shared ViewTabBar And Pyqtgraph Frames](codex-shared-viewtabbar-and-pg-frames.md) | Touching ViewTabBar QSS, TimeDomain or analysis-section view tab | See lesson |
| [Codex FFT Spectrum Time Preview](codex-fft-spectrum-time-preview.md) | Load when changing the FFT spectrum UI, FFT overlay source routing, or `PgLineCanvas.plot_spectra`. | See lesson |
| [Analysis View-All Visual Padding](codex-analysis-view-all-visual-padding.md) | Touching pyqtgraph analysis canvas Home/View-All behavior for FFT, | See lesson |
| [Analysis Section State Needs Pane-Local Sources](codex-analysis-section-state-needs-pane-local-sources.md) | Work on analysis View tabs, split panes, FFT source colors, or project | See lesson |
| [Tick Density Lives In Chart Toolbar Popout](codex-tick-density-toolbar-popout.md) | Touching global tick-density controls, Inspector persistent chart | See lesson |
| [Codex Time Range Preserve Xaxis Draft](codex-time-range-preserve-xaxis-draft.md) | Changing time-range toggles, custom X-axis controls, or time-domain | See lesson |
| [Analysis Bottom Axis Explicit Ticks Retick On Range Change](analysis-bottom-axis-explicit-ticks-retick-on-range-change.md) | Changing pyqtgraph Analysis bottom-axis tick generation from adaptive density to explicit `AxisItem.setTicks(...)`. | See lesson |
| [Bottom Tick Fitter Reject Over-Fine Not Thin](pyqt-ui/2026-06-17-bottom-tick-fitter-reject-overfine-not-thin.md) | Touching `_apply_target_bottom_ticks` / `_fit_x_tick_labels` target-count tick fitting; FFT/heatmap X ticks non-round or truncated short of the right edge. | `tests/ui/test_pg_heatmap_canvas.py` |
| [Signal Time-Window Heatmap Coverage Extents](signal-time-window-heatmap-coverage-extents.md) | Touching FFT-vs-Time, Order/COT, or any heatmap that plots a matrix | See lesson |
| [Qt Render Probes Isolate QSettings](codex-qt-render-probes-isolate-qsettings.md) | Writing or running Qt screenshot/render probes, smoke scripts, or UI | See lesson |
| [Pyqt Heatmap Slice Curve AA Interaction Guard](pyqt-heatmap-slice-curve-aa-interaction-guard.md) | Touching `PgHeatmapCanvas` slice-curve rendering, slice marker | See lesson |
| [Pyqt Heatmap Copy Includes Widget Overlays](pyqt-heatmap-copy-includes-widget-overlays.md) | Touching heatmap copy/export, `PgHeatmapCanvas.grab_pixmap`, or | See lesson |
| [Status Chrome Must Keep Glyphs Inside Rounded Hosts](codex-status-hint-button-geometry.md) | Changing the bottom status-line hint bar, QuickRef `?`, compute-progress label, Inspector 「使用说明」, or QStatusBar.showMessage | See lesson |
| [PyQt Drag Event MimeData Lifetime](pyqt-drag-event-mimedata-lifetime.md) | Writing pytest-qt tests that manually construct `QDragEnterEvent`, | See lesson |
| [Overlay Live Visibility Retick](codex-overlay-live-visibility-retick.md) | Touching TimeDomain overlay-mode live visibility toggles for filter | See lesson |
| [Status Facts Preserve Their Field Semantics](b5-status-facts-preserve-field-semantics.md) | Editing the Acquisition Cockpit recording fact stream or its | See lesson |
| [Pinned Protocol Adapters Own Vendor ABI](codex-pinned-protocol-adapters-own-vendor-abi.md) | Implementing or reviewing Seed&Key, native DLL calls, multi-part XCP | See lesson |
| [Frozen Probes Do Not Require Console Streams](codex-frozen-probes-do-not-require-console-streams.md) | Adding a hidden child command, import probe, parser subprocess, or | See lesson |
| [Claude Native Wrapper Stub Recovery](claude-native-wrapper-stub-recovery.md) | `claude` resolves to the global npm install but prints `claude native binary not installed` on Apple Silicon. | See lesson |
| [PyQt Dialog Scroll Keeps Actions Visible](pyqt-dialog-scroll-keeps-actions-visible.md) | Touching PyQt dialogs with header/body/footer layouts, especially chart options or settings dialogs with enough fields to exceed short laptop screens. | See lesson |
| [Shared Wheel Dispatch Needs Event-Route Coverage](shared-wheel-dispatch-needs-event-route-coverage.md) | Changing the shared pyqtgraph ``_ModifierWheelViewBox`` wheel-dispatch payload or any canvas ``_handle_wheel_dispatch`` callback signature. | See lesson |
| [Relocated Inspector Fields Keep Their Trailing Alignment](inspector-relocated-field-keeps-trailing-alignment.md) | Moving a capped Inspector control from a `QFormLayout` into a | See lesson |
| [FFT-vs-Time Custom-X Cache Invalidation](codex-fft-time-custom-xaxis-cache-invalidation.md) | Change a display control whose semantics are absent from the | See lesson |
| [Qt Worker Callbacks Retain Run Context](codex-qt-worker-callback-context.md) | Changing worker completion/progress callbacks or QThread cleanup in | See lesson |
| [Release Version Labels Stay Synchronized](codex-release-version-labels-stay-synchronized.md) | Bumping the TraceLab application release version, especially when its | See lesson |
| [Help Screenshot Generator Must Follow The Current Analysis Service](codex-help-screenshot-generator-follows-analysis-service.md) | Regenerating application-help screenshots after analysis orchestration, | See lesson |
| [Custom X Axis Title Includes Source Unit](custom-x-axis-title-includes-source-unit.md) | Changing the TimeDomain label used for a channel-backed custom X axis. | See lesson |
| [PowerShell Foreach Output Must Be Collected Before Piping](codex-powershell-foreach-pipeline-grouping.md) | Building Windows PowerShell commands that send the output of a | See lesson |
| [Keep Headless PyQt Test Fixtures And Modals Deterministic](codex-pytest-ui-suite-fixtures-and-modals.md) | Running explicit PyQt test-file lists, especially after adding a | See lesson |
| [Guard QTreeWidget Checkbox Handlers By Column](codex-qt-tree-itemchanged-column-guard.md) | Editing icons, tooltips, colors, or other item data in a | See lesson |
| [Co-axis Dual Cursor Must Retain Every Member Extremum](codex-coaxis-dual-cursor-extrema.md) | Changing dual-cursor min/max markers, co-axis groups, or TimeDomain | See lesson |
| [Channel Config Picker Uses Structured Rows](codex-channel-config-picker-structured-rows.md) | Changing the TimeDomain saved-channel configuration picker or its | See lesson |
| [Channel Config UI Needs Host-Width Render Proof](codex-channel-config-host-geometry-render.md) | Changing the channel configuration rail, its combo popup, or the | See lesson |
| [CRC-like curves need raw profiling, an AA gate, and a cached smooth layer](crc-like-high-variation-envelope-rendering.md) | A modest-size CRC, rolling counter, byte-valued, or dense discrete time-domain channel is slow to select, pan, or zoom, especially when the UI reports that antialiasing is active. | See lesson |
| [Channel Tree Leaf Delegate Geometry](codex-channel-tree-leaf-delegate-geometry.md) | Changing selected-state presentation or icons in the channel tree. | See lesson |
| [QMessageBox QSS Content Width](codex-qmessagebox-qss-content-width.md) | Adding or changing text buttons in a styled QMessageBox, especially | See lesson |
| [Approved HTML Requires Operation Parity](codex-approved-html-operation-parity.md) | A user supplies or approves an HTML prototype as the implementation | See lesson |
| [Release Notes Cover Implemented Features](codex-release-notes-cover-implemented-features.md) | Preparing or correcting a TraceLab release entry while the checkout contains implemented user-facing feature work. | See lesson |
| [Frozen Import Dependencies Need One Contract](codex-frozen-import-dependency-contract.md) | Adding, removing, or packaging a supported data-file importer whose | See lesson |
| [Channel Tree Refresh Must Not Detach A View File](codex-channel-tree-refresh-preserves-view-state.md) | Refreshing channel rows after a channel-editor add/remove operation, | See lesson |
| [Lite SciPy Pruning Needs Frozen Import Smoke](codex-lite-scipy-pruning-smoke.md) | Reducing SciPy collection or native DLLs in the Windows analyzer-only | See lesson |
| [Channel Configuration Manager Must Open Above the Taskbar](codex-channel-config-manager-taskbar-height.md) | Changing the default geometry or fixed-height regions of the Channel | See lesson |
| [Pyqtgraph TimeDomain Shared-X Consumer Budget](pg-timedomain-shared-x-consumer-budget.md) | Change TimeDomain buffered pan/zoom, resize settling, selection delta, | See lesson |
| [Batch Output Identity Must Survive Publish Races](signal-processing/2026-07-28-batch-output-identity.md) | Batch exports derive paths for multiple sources, groups, channels, or recipes, especially when names contain Unicode or an output directory is reused. | See lesson |
| [Batch Dynamic Scroll Panes Need Minimum Content Policy](batch-dynamic-scroll-pane-size-policy.md) | Changing BatchSheet columns, dynamic method fields, or any | See lesson |
| [Batch Output Validation Has One Pure Authority](batch-output-validation-single-authority.md) | Adding or changing batch output fields, formats, sizes, conflict policies, resume settings, or UI preflight behavior. | See lesson |
| [Batch Render Facts Must Use Producer-Shaped Tests](batch-render-facts-use-producer-contract.md) | Adding or renaming effective analysis facts shown in batch titles, subtitles, labels, or manifests. | See lesson |
| [Batch Operations Keep Runtime State Out Of Presets](batch-operations-runtime-state.md) | Changing BatchSheet run lifecycle, manifest resume, retry-failed, worker arguments, or consecutive-run result handling. | See lesson |
| [Qt Batch Render Proof Includes CJK Glyph And Ink Coverage](batch-render-cjk-glyph-coverage.md) | Changing Qt batch text, PNG output, or cross-platform font fallback. | `tests/test_batch_render_qt.py::test_cjk_font_support_and_header_ink_proof` |
| [Qt Offscreen Batch Rendering Owns GUI Thread And Application Lifecycle](signal-processing/2026-08-02-qt-batch-render-lifecycle.md) | Changing Qt batch dispatch, scene paint, PNG encode, DPI metadata, or render probes. | `tests/test_batch_render_qt.py`; native Cocoa heartbeat |
| [Batch Task List Height Follows Its Information](batch-task-list-information-weighted-height.md) | Changing BatchSheet task preview rows, task statuses, disclosure behavior, or the bottom task-list layout. | See lesson |
| [Raw Wheel Pixel Delta Survives Scene Routing](raw-wheel-pixel-delta-survives-scene-routing.md) | Changing pyqtgraph wheel routing, modifier zoom behavior, the | See lesson |
| [Qt Timer Rate Limits Need A Timeout-Time Guard](qt-timer-rate-limit-recheck-at-timeout.md) | Implementing or reviewing a hard interaction refresh-rate ceiling with | See lesson |
| [Overlay Wheel Zoom Covers All Tick Densities](codex-overlay-wheel-zoom-covers-all-tick-densities.md) | Changing overlay Y-axis Shift-wheel zoom, nice-step selection, range | See lesson |
| [Channel Tree Selection Color Has Multiple Painters](codex-channel-tree-selection-color-has-multiple-painters.md) | Changing the selected-row color or painting behavior of the Analyzer | See lesson |
| [ListWidget On White Needs Dark Highlighted Text](listwidget-on-white-needs-dark-highlighted-text.md) | Styling a QListWidget on a white Analyzer surface, especially Channel | See lesson |
| [Channel Tree Drag Selection Guard](codex-channel-tree-drag-selection-guard.md) | Changing channel-tree selection modes or mouse press, move, release, | See lesson |
| [Codex Overlay Wheel Anchor Invariants](codex-overlay-wheel-anchor-invariants.md) | Load when changing overlay wheel zoom, nice-step selection, tick | See lesson |
| [Overlay Free-Phase Changes Need A Consumer Audit](codex-overlay-free-phase-consumer-audit.md) | Changing an overlay or analysis Y-wheel transform from globally aligned | See lesson |
| [Nice-Step Tolerance Must Check Neighboring Candidates](codex-nice-step-tolerance-checks-neighbors.md) | Adding an approximate nice-step guard around a helper that deliberately | See lesson |
| [Tick Label Truthfulness Comes Before Compactness](codex-tick-label-truthfulness-before-compactness.md) | Changing tick formatting, explicit `AxisItem.setTicks()` labels, axis | See lesson |
| [Superseded Plans Use New Dated Files](codex-superseded-plans-use-new-dated-files.md) | Revising an approved or committed implementation plan after its core | See lesson |
| [Numeric Hazard Rates Need The Real Caller Path](codex-numeric-hazard-rate-needs-caller-path.md) | Using a numerical sweep or extracted-expression probe to justify a | See lesson |
| [Codex PG Subplot Reuse Needs Realized Geometry](codex-pg-subplot-reuse-needs-realized-geometry.md) | Changing or reviewing time-domain subplot selection-delta reuse, | See lesson |
| [Identity-sensitive Y-fit must not fall back to an ambiguous display label](pyqt-ui/2026-07-30-identity-sensitive-yfit-must-not-fallback-to-display-label.md) | Identity-sensitive canvas paths have both a composite channel key and a display label. | See lesson |
| [`dict.setdefault` bypasses aliased-key resolution in a dict subclass](pyqt-ui/2026-07-30-dict-setdefault-bypasses-aliased-key-resolution.md) | A dict subclass aliases external labels to stored composite keys. | See lesson |
| [`np.convolve(mode="same")` follows the longer operand's length](signal-processing/2026-07-30-convolve-same-output-length-follows-longer-operand.md) | A UI-controlled smoothing window may be longer than the selected signal. | See lesson |
| [An actionable audit needs a fixed commit SHA](refactor/2026-07-30-audit-baseline-requires-commit-sha.md) | An audit reports source counts, line locations, probes, priorities, or estimates. | See lesson |
| [Canvas backref write-through needs an explicit whitelist](pyqt-ui/2026-07-30-canvas-backref-write-through-needs-explicit-whitelist.md) | A collaborator delegates unknown attribute reads or writes to a shared canvas. | See lesson |
| [Diagnostic throttles must account for every pending count](diagnostic-throttle-pending-count-lifecycle.md) | Changing a bounded diagnostic throttle, its rollover, eviction, or shutdown behavior. | See lesson |
| [整目录随包的组件会让打包工具漏掉标准库模块](windows-vendored-packages-hide-stdlib-imports.md) | 升级 `pyxcp`、`pya2l` 或其依赖，重建构建环境，或从构建环境里删包。 | Full 构建脚本的包内自检 |
| [不要把 partial 直接连到 destroyed](destroyed-partial-collected-before-qt-object.md) | 需要在 Qt 对象销毁时做清理，并给回调带上参数。 | `pytest tests/ui_kit/test_destroyed_hooks.py` |
| [Windows Vendoring Network Failures Keep The Gate Red](codex-windows-vendoring-network-retry.md) | A Windows folder build fails while pip vendors the pinned Vector/XCP | See lesson |
| [Batch Render Degradation Stops At The Probe](batch-render-degradation-stops-at-probe.md) | Changing batch image/PDF backend imports, effective output selection, | See lesson |
| [Windows Popup Pixel Probes Need Topmost Host And Frame Geometry](pyqt-ui/2026-07-31-windows-popup-pixel-probes-need-topmost-host-and-frame-geometry.md) | Verifying a translucent, rounded Qt popup or tooltip on a real Windows desktop with `QScreen.grabWindow(0)`. | See lesson |
| [Close Batch Spool Mmaps Before Cleanup](batch-spool-mmap-close-before-cleanup.md) | Changing batch series spooling, memory-mapped array loading, grouped | See lesson |
| [Manifest Resume Requires Complete Source Facts](manifest-resume-requires-complete-source-facts.md) | Changing manifest validation, resume lookup, source provenance facts, | See lesson |
| [Register Lazy Locators Before Group Identity](batch-register-lazy-locators-before-group-identity.md) | Changing lazy batch `source_paths`, locator registration, task/group | See lesson |
| [Acceptance Evidence Must Prove Physical Artifacts](acceptance-evidence-rejects-artifact-aliases.md) | An acceptance harness claims exact artifact counts, grouping semantics, | See lesson |
| [Batch UI Separates Sparse Defaults From Missing Facts](batch-ui-sparse-defaults-preserve-missing-facts.md) | Applying full batch recipes, incremental parameter patches, or | See lesson |
| [Batch Preview Never Escalates Full-Cost Probes](batch-preview-never-escalates-full-cost-probes.md) | Resolving lazy source descriptors or output identities during a batch | See lesson |
| [Batch Deferred Terminals Preserve Task Order](batch-deferred-terminals-preserve-task-order.md) | Deferring batch task terminal events or progress callbacks until a | See lesson |
| [Batch Preview Probe Failure Stays Planning-Local](batch-preview-probe-failure-stays-planning-local.md) | Adding metadata-only source probing to a no-load preview that runs | See lesson |
| [Custom X Unit Cohort Follows Drawable Eligibility](custom-x-unit-cohort-after-eligibility.md) | Changing multi-source TimeDomain custom-X range filtering, finite-X | See lesson |
| [Producer Result Contracts Include Mock Consumers](producer-result-contract-mock-consumers.md) | Changing a shared producer from a primitive payload such as a list or | See lesson |
| [Batch UI Layout Migrations Isolate Hidden And Method State](batch-ui-layout-migrations-isolate-hidden-and-method-state.md) | Replacing a Batch Qt form/layout while retaining compatibility widgets, | See lesson |
| [Full Qt UI Gate Must Finish Before It Is Evidence](qt-full-ui-stylesheet-gate-must-finish.md) | A change requires the complete `tests/ui` stability gate, especially | See lesson |
| [Paired Qt Editors Sync Before Aggregate State Reconstruction](paired-qt-editors-sync-before-aggregate-state.md) | A slider and spinbox edit the same value while one handler rebuilds an | See lesson |
| [Batch Range Modes Need Exclusive Layout Pages](batch-statistics-range-mode-layout.md) | Adding a compact Batch setting that changes a one-line control group | See lesson |
| [Batch Custom-X Statistics Need Major Legs Before Range Clipping](batch-custom-x-major-legs-before-range-clipping.md) | Changing Batch time-chart statistics for channel-backed X, especially | See lesson |
| [Available-Per-Source Custom X Must Share a Logical Source With Its Target](batch-available-per-source-custom-x-coavailability.md) | Changing Batch time-chart custom-X candidates, task expansion, | See lesson |
| [Batch Non-Finite Values Stay Out Of Identity And Warning Bounds](batch-nonfinite-values-stay-out-of-identity-and-warning-bounds.md) | Changing batch recipe normalization, recipe fingerprints, heatmap | See lesson |
| [Qt Composite Disabled Cues Follow Effective State](qt-composite-disabled-cues-follow-effective-state.md) | Changing disabled styling or interaction cues on a composite Qt | See lesson |
| [Free-Config Batch RPM Keeps Its Logical Source](batch-free-config-cross-source-rpm-pairing.md) | Editing BatchSheet free-config order analysis, RPM-channel selection, | See lesson |
| [Changelog Slides Keep Recent Front And Pack History At End](changelog-slides-reserve-bottom-safe-area.md) | Adding or editing entries in the application-help changelog deck. | See lesson |
| [Qt Popup Singletons Validate The C++ Lifetime](qt-popup-singleton-validates-cpp-lifetime.md) | Keeping a parentless QWidget or popup in a Python class-level singleton | See lesson |
| [Zsh Path Variables Can Clobber Command Search](zsh-path-variable-clobbers-command-search.md) | Writing an inline zsh loop or helper that assigns a shell variable | See lesson |
| [TimeDomain X-Axis Interaction Keeps Layout Stable](timedomain-xaxis-interaction-keeps-layout-stable.md) | Changing TimeDomain target X ticks, X-range interaction, the interaction quiet window, or bottom AxisItem sizing. | See lesson |
| [Action Button Natural Height Under Wrapped Label Pressure](pyqt-ui/2026-08-08-action-button-natural-height-under-wrapped-label-pressure.md) | A compact vertical Qt form places a user action between elastic controls and a word-wrapped description, especially during mode switching or widget reparenting. | See lesson |
| [Validate FRF Data After Applying The Shared Physical-Time Mask](frf-range-mask-before-data-validation.md) | Changing FRF range selection, timebase validation, or GUI/Batch | See lesson |
| [Deferred Analysis Restore Uses Stable View Identity](deferred-analysis-restore-uses-stable-view-identity.md) | Adding deferred project restore or asynchronous compute for analysis | See lesson |
| [Text Actions Must Not Reuse Icon-Only QSS Roles](pyqt-ui/2026-08-09-text-action-role-avoids-icon-qss-height.md) | Adding or reviewing a textual button in a compact Qt form that uses a | See lesson |
| [Batch Picker Layout Uses The Current Stack Page And Readable Empty State](batch-current-stack-page-and-empty-picker-height.md) | Changing a Batch stacked field that swaps compact and multi-row pages, or the signal-picker popup's empty/list geometry. | See lesson |
| [Batch Filter Fields Share One Form Column](batch-filter-fields-share-form-column.md) | Editing batch dialog form rows that wrap short combo/spin editors, | See lesson |
| [Comma List Inputs Accept Chinese Separators](comma-list-inputs-accept-chinese-separators.md) | Adding or editing a user-typed comma-separated field (slice | See lesson |
| [Binary Batch Combos Prefer SegmentedChoice](binary-batch-combos-prefer-segmented-choice.md) | Replacing or reviewing a product control that has exactly two fixed | See lesson |
| [Chart Statistics UI Redesigns Keep Param Wiring](chart-statistics-ui-keep-param-wiring.md) | Restyling Batch 图内统计 (SegmentedChoice, chips, field bars) or any | See lesson |
| [Analysis View Tests Must Seed Attachments](analysis-view-tests-seed-attachments.md) | Writing or updating integration tests that switch into FFT / FFT-vs-Time / | See lesson |
| [Codex Analysis Mode Entry Applies View Params](codex-analysis-mode-entry-apply-view-params.md) | Load when changing analysis mode entry (`_on_mode_changed` / `_enter_fft_mode`) or any path that can capture live Inspector params into an analysis View. | See lesson |
| [Guard programmatic analysis-View restore at both signal and projection boundaries](codex-analysis-view-restore-projection-guards.md) | Changing analysis View application, project restore, shared Inspector | See lesson |
| [Channel Tree Uses visualRect And Fixed Pts Width](codex-channel-tree-stable-visualrect-pts-fixed.md) | Changing channel-tree selection chrome, checkbox painting, Pts column | See lesson |
| [Stateful Icon Buttons Need active QSS And String Attrs](codex-stateful-icon-button-active-qss.md) | Adding or changing a non-checkable icon `QToolButton` whose on/off | See lesson |
| [Fixed-size bytearray headers must use equal-length slice assigns](codex-bytearray-slice-assign-fixed-size.md) | Packing fixed binary headers with `bytearray(N)` and slice assignment. | See lesson |
| [QSS Combined qproperty Flags Need Quotes](qss-qproperty-combined-flags-need-quotes.md) | Editing `mf4_analyzer/ui_kit/style.qss` (or any app-wide QSS template), | See lesson |
| [QSS 类型规则接管原生子控件](qss-type-rule-owns-native-subcontrols.md) | 在 `style.qss` 加/改带盒模型属性的裸类型规则、给按钮挂菜单，或控件出现多余字形 / 缺箭头 / 箭头被裁。 | `pytest tests/ui_kit/test_qss_subcontrol_coverage.py tests/ui/test_menu_button_contract.py`；Cocoa `scripts/probe_ui_chrome.py menu-buttons subcontrols` |
| [FFT Preview Only Refines an Armed Range](fft-preview-zoom-no-auto-arm-time-range.md) | Changing FFT time-preview pan/zoom wiring, shared `chk_range` | See lesson |
| [Confirm Controller Draft Before Compute](analysis-compute-confirm-unchecked-local-range.md) | Wiring analysis compute entry points (`do_fft` / `do_fft_time` / | See lesson |
| [「全部」按模式分流：时域用已绘时长，分析页回 full](time-range-all-uses-plotted-extent.md) | Changing Inspector「全部」/ `_plotted_time_extent` / analysis-mode framing | See lesson |
| [ViewState Composite-Key Tables Stay In Sync](codex-viewstate-composite-key-tables-stay-in-sync.md) | Touching `remap_view_fids`, close-file ViewState cleanup, or any | See lesson |
| [Toast providers stay weak; selected expanders avoid QMacStyle primitives](qt-lifecycle-toast-and-macstyle-expander.md) | ``Toast(margin_provider=bound_method)``; Darwin channel-tree | See lesson |
| [FFT Time Preview Empty Keeps Y Graticule](fft-time-preview-empty-keeps-y-graticule.md) | Changing `PgLineCanvas` time-preview overlay grid, `_build_time_y_grid`, empty `plot_time_preview([])`, or `full_reset`. | See lesson |
| [UltraView Time Capture Uses Plotted Ink And Stable Digest](ultraview-time-capture-ink-and-stable-digest.md) | Changing UltraView preview capture, `_host_has_real_result`, presentation digest, or `source_revision_for` in the time-preview path. | See lesson |
| [UltraView Digest Leaves Cover Every Cache-Key Shape](ultraview-digest-leaf-covers-every-cache-key-shape.md) | Changing `_digest_leaf` / `_digest_key` / `_pane_cache_keys`, adding a section to `SOURCE_SECTIONS`, or adding an analysis cache-key type. | See lesson |
| [Independent Tool Window Must Clear Transient Parent](independent-tool-window-must-clear-transient-parent.md) | Adding or changing a non-modal QDialog tool window parented to MainWindow | See lesson |
| [UltraView Idle Recapture Keeps Armed Cursor And Cursor Digest](ultraview-idle-digest-keeps-armed-cursor.md) | Changing UltraView capture, presentation digest, `hide_transient_overlays`, idle recapture, or copy-as-image pill compositing. | See lesson |
| [Channel Tree Selected Fill Must Stay Rectangular](codex-channel-tree-selected-fill-must-stay-rectangular.md) | Changing channel-tree selected-row QSS, `drawBranches`, or the | See lesson |
| [QDrag.exec_ Must Outlive Its Source Widget](ultraview-qdrag-exec-must-outlive-source.md) | Implementing or testing Qt drag-drop that rebuilds the library, grid, | See lesson |
| [Toolbar Enable Matrix At Construction](pyqt-ui/2026-08-14-toolbar-enable-matrix-at-construction.md) | Changing toolbar button enable/disable rules, `set_enabled_for_mode`, or any gated QPushButton whose live state is applied only on a later event. | See lesson |
| [CAN Log Probe Samples Decode And Defers ZOH](2026-08-14-can-log-probe-sample-and-lazy-zoh.md) | Changing BLF/CANoe ASC import, DBC probe strength, ChannelFrame/lazy ZOH assemble, or UI copy that reports decoded frame counts. | See lesson |
| [ColorBarItem setLevels Poisons Live Drag](pyqt-ui/2026-08-14-colorbar-setlevels-poisons-live-drag.md) | Heatmap colorbar drag, `ColorBarItem.setLevels`, inspector `apply_params` of `z_floor`/`z_ceiling`, `levels_changed`, or locked-levels sibling mirror. | See lesson |
| [Project Open Recomputes Every Analysis View](project-open-recomputes-every-analysis-view.md) | Changing project save/open, analysis View restore, FFT pane.sources capture, or any path that used to call `do_fft` / `do_order_time` / `do_fft_time` / `do_frf` after loading a `.tlproj`. | See lesson |
| [UltraView Zoom Maps Receiver Local Pos](pyqt-ui/2026-08-14-ultraview-zoom-maps-receiver-local-pos.md) | UltraView board zoom, Ctrl+wheel, trackpad pinch, `handle_zoom_wheel`, `handle_pinch`, or `_cursor_in_scroll_viewport`. | See lesson |
| [QLabel Pixmap Scale To ContentsRect](pyqt-ui/2026-08-14-qlabel-pixmap-scale-to-contentsrect.md) | Fitting a pixmap into a `QLabel` that has QSS `padding`, especially UltraView `QLabel#ultraViewCardImage`. | See lesson |
| [UltraView Full-Bleed Canvas Parks Fit At Origin](pyqt-ui/2026-08-14-ultraview-full-bleed-fit-origin.md) | Changing UltraView `FloatingLayout.board`, BoardScrollArea geometry, `zoom_fit`, or zoom-at-cursor scroll math. | See lesson |
| [工程换文件夹后不能把路径变化当成来源变化](project-restore-moved-native-source-identity.md) | 修改 MF4 原采样率来源标识、派生通道校验，或给工程文件新增内容指纹。 | `pytest tests/ui/test_legacy_project_samples.py tests/test_channel_edit_log.py` |
| [Project Restore Progress Yields The Event Loop](project-restore-progress-yields-event-loop.md) | Changing project open, analysis-view restore scheduling, compute progress, or any `processEvents` on the restore path. | See lesson |
| [UltraView Card Context Follows Page Selection](pyqt-ui/2026-08-14-ultraview-card-context-follows-selection.md) | Changing UltraView `CardContextIsland`, Esc, empty-canvas click, `UltraViewPage._selected`, or `FreeGridBoard` gesture selection. | See lesson |
| [UltraView Overlap Previews Then Translates Without A Modal](pyqt-ui/2026-08-14-ultraview-overlap-asks-auto-avoid.md) | Changing UltraView free-grid drag/resize commit, overlap toasts, `plan_layout`, or `plan_overlap_avoidance`. | See lesson |
| [UltraView Island SizeHint Uses isHidden](pyqt-ui/2026-08-14-ultraview-island-sizehint-uses-ishidden.md) | Changing UltraView floating-island `sizeHint`, `GlobalIsland.set_edit_visible`, or `_chrome_sizes` / `_apply_floating_layout` geometry. | See lesson |
| [UltraView QSS ID Ignores Ancestor Qualifier](pyqt-ui/2026-08-14-ultraview-qss-id-ignores-ancestor.md) | Styling an UltraView control with a page-level QSS descendant plus a child `#objectName`, especially `ultraViewGlobalPresentationButton`. | See lesson |
| [UltraView Stale Means Digest Mismatch; Sync Recaptures](pyqt-ui/2026-08-14-ultraview-stale-means-digest-sync-recaptures.md) | Changing UltraView card status, `derive_preview_status`, presentation digest, idle recapture, Board sync/refresh, or the ToolRail 「一键更新源」 batch path. | See lesson |
| [Heatmap Slice Y-Fit Uses Visible X](pyqt-ui/2026-08-14-heatmap-slice-yfit-uses-visible-x.md) | Changing FFT-vs-Time / Order slice context menus, `y_autofit_handler`, or slice amplitude ranging. | See lesson |
| [UltraView Zoom Zero Local Is Not Cursor](pyqt-ui/2026-08-14-ultraview-zoom-zero-local-is-not-cursor.md) | UltraView board zoom, Ctrl+wheel, trackpad pinch, `_cursor_in_scroll_viewport`, or any fix that maps `event.position()` as the zoom anchor. | See lesson |
| [Compute Progress Elides From QSS Chrome Not Long Copy](pyqt-ui/2026-08-14-compute-progress-elides-from-qss-chrome.md) | Changing `ComputeProgressWidget`, status-bar load/compute labels, or QSS for `#computeProgressLabel` / `#computeProgressBar`. | See lesson |
| [UltraView Edge Rejects Instead Of Shrinking Neighbours](pyqt-ui/2026-08-14-ultraview-edge-shrinks-neighbors.md) | Changing UltraView free-grid drag/resize commit, `FEEDBACK_OUT_OF_GRID`, `plan_layout`, or `plan_neighbor_shrink`. | See lesson |
| [UltraView Layout Rail Tracks Template Mode](pyqt-ui/2026-08-14-ultraview-layout-rail-tracks-template.md) | Changing UltraView `ToolRail` button order, layout/free-grid `active` chrome, or `_sync_button_states`. | See lesson |
| [Idle Quality Follows Local Canvas Activity](idle-quality-follows-local-canvas-activity.md) | Changing pyqtgraph idle-AA / idle-quality timers, especially any `QApplication.mouseButtons()` gate on `PgLineCanvas` or a sibling canvas. | See lesson |
| [FFT Spectra Must Peak-Hold, Not Min/Max-Fill](codex-fft-spectrum-peak-hold.md) | Changing `PgLineCanvas` spectrum plotting, `_spectrum_plot_arrays`, | See lesson |
| [Dialog QToolButton Chrome Must Spare SearchField Icons](codex-dialog-toolbutton-chrome-spares-search-field.md) | Adding dialog-wide `QToolButton` / `QPushButton` QSS, embedding | See lesson |
| [`is_pandas_dataframe` Reads `sys.modules`, Never `import`s](codex-pandas-lazy-import-avoids-collect-all.md) | Touching `channel_frame.py`'s `is_pandas_dataframe`/`is_tabular_frame`, or adding a new lazy/optional dependency check in `mf4_analyzer/io`. | `tests/test_channel_frame.py` |
| [A Progress Pump Makes The Render Re-Entrant](pyqt-ui/2026-08-15-progress-pump-makes-the-render-reentrant.md) | Adding/touching any `processEvents` on a render path, the time-domain View switch pipeline, or a `singleShot(0)` that navigates to a View. | `tests/ui/test_view_switch_reentrancy.py`; `rg -n "processEvents\(\)" mf4_analyzer/ui` |
| [Heatmap Slice Follows Live View](pyqt-ui/2026-08-15-heatmap-slice-follows-live-view.md) | Changing FFT-vs-Time / Order heatmap slice refresh, `sigRangeChangedManually`, `_handle_wheel_dispatch`, Home/`reset_view_to_data_extents`, or `_slice_axis_range`. | See lesson |
| [UltraView Viewport Gestures Route At CanvasHost Scope](pyqt-ui/2026-08-16-ultraview-viewport-gesture-router.md) | Changing UltraView pan/zoom/pinch/space handling, adding an interactive | See lesson |
| [UltraView Zoom Settles After Scroll; Fit Fills To 300%](pyqt-ui/2026-08-16-ultraview-zoom-settle-and-fit-fill.md) | Changing UltraView board zoom, `zoom_fit` / 适应, elastic `workspace_extent`, `_broadcast_zoom`, or ToolRail 「一键更新源」 / `sync_preview` navigation. | See lesson |
| [UltraView Open Parks On Fit, Not Leftover Viewport](pyqt-ui/2026-08-16-ultraview-open-fits-content.md) | Changing UltraView window open/present, Board switch, `fit_on_open`, `_apply_initial_viewport`, `_restore_viewport_from_board`, or persisted `board.viewport` restore. | See lesson |
| [UltraView Zoom Anchors On Canvas Metrics, Not `logical * zoom`](pyqt-ui/2026-08-16-ultraview-zoom-anchor-is-not-linear.md) | Changing UltraView zoom anchoring, the free-grid grid↔pixel map (`rect_to_pixels` / `pixel_to_origin` / `pixels_to_grid_delta`), `scale_grid_metrics`, or anything that moves the signed elastic origin. | See lesson |
| [QSS Polish Overrides Python setFixedSize](pyqt-ui/2026-08-16-qss-polish-overrides-python-fixed-size.md) | Pairing a Python `setFixedSize` / `setMinimumSize` with QSS `min-width` / `min-height` on the same UltraView control. | `tests/ui/test_ultraview_chrome.py`; `docs/analyzer/verify/2026-08-16-daily-followup/qss-python-size-inventory.md` |
| [Shared Cursor Pill Needs A Section Gate](pyqt-ui/2026-08-16-shared-pill-needs-section-gate.md) | Routing time-domain cursor / dual-cursor readout into the shared ChartStack pill from an analysis canvas, View restore, or FRF/FFT tab switch. | `tests/ui/test_project_session.py`; `tests/ui/test_split_routing.py` |
| [Tools Installing App QSS Pollute The Test Session](pyqt-ui/2026-08-16-tools-installing-app-qss-pollutes-test-session.md) | Importing or running a `tools/` visual harness inside pytest, or adding a test that calls `qApp.setStyleSheet` without restoring the previous sheet. | `tests/conftest.py`; `tests/test_verify_ultraview_visuals.py` |
| [UltraView Fit Fill Is Vertically Stage-Centered](pyqt-ui/2026-08-17-ultraview-fit-fill-vertical-center.md) | Changing UltraView `_content_fill_rect`, `zoom_fit`, `_apply_zoom_and_center` origin, `SAFE_MARGIN` vs parking `fit.y`, or session-camera restore. | See lesson |
| [UltraView Card Preview Uses Capture Aspect](pyqt-ui/2026-08-18-ultraview-preview-reading-gutter.md) | Changing UltraView card preview scaling, `QLabel#ultraViewCardImage` alignment, `_fit_card_image`, export `_draw_preview`, or `preview_reading_box`. | See lesson |
| [UltraView Micro-grid Coordinate Space](2026-08-19-ultraview-microgrid-coordinate-space.md) | Increasing Free Grid placement precision or changing its persisted coordinate scale. | See lesson |
| [UltraView Preview Fit Uses Logical Pixels](pyqt-ui/2026-08-19-ultraview-preview-logical-fit.md) | Changing an UltraView preview-to-Free-Grid aspect-fit path. | See lesson |
| [UltraView Card Fit Hugs Current Scale](pyqt-ui/2026-08-20-ultraview-card-fit-hugs-current-scale.md) | Changing UltraView Card Fit / 「按原图比例」, `solve_card_fit`, `fit_rect_for_aspect`, first-insert auto-aspect, or spec F3. | See lesson |
| [UltraView Preview Paints Every Plan Rect](pyqt-ui/2026-08-20-ultraview-preview-paints-every-plan-rect.md) | Changing UltraView free-grid drag/resize preview, `GhostOverlay.set_move_previews`, pointer coalescing, or collision/safety paint. | See lesson |
| [UltraView Selection Chrome Follows Bounds](ultraview-selection-chrome-follows-bounds.md) | Changing UltraView selection toolbar placement, Card hover chrome, author flyouts, or release-rail tool visibility. | See lesson |
| [UltraView Feedback Reprojects Only On Change](pyqt-ui/2026-08-22-ultraview-feedback-reprojects-only-on-change.md) | Changing UltraView move/resize feedback, edge auto-pan, pointer coalescing, transparent overlays, or Cocoa backing-store recovery. | See lesson |
| [UltraView Selected State Is Blue](pyqt-ui/2026-08-22-ultraview-selected-state-is-blue.md) | Changing UltraView rail, island, presentation, library selected-row, canvas glow, or CanvasHost flyout stacking. | See lesson |
| [UltraView Mixed Selection Is One Plan](pyqt-ui/2026-08-22-ultraview-mixed-selection-is-one-plan.md) | Changing UltraView mixed card+author nudge/delete, `set_free_grid_rects`, `apply_author_nudge`, or Board history funnels. | See lesson |
| [Windows Sidecar Fsync Needs A Writable Handle](codex-windows-sidecar-fsync-writable-handle.md) | Changing UltraView sidecar archive persistence or its durable-write | See lesson |
| [Windows A2L Config Paths Round Trip](windows-a2l-config-path-roundtrip.md) | Changing Acquisition config scalar encoding, parsing, or persisted A2L | See lesson |
| [UltraView Live Editor Suppresses Persisted Text](ultraview-live-editor-suppresses-persisted-text.md) | Editing an existing UltraView text object, shape label, or connector | See lesson |
| [Frozen Windows Defers New View Activation](frozen-windows-defer-new-view-activation.md) | Changing the path from a View-tab ``+`` click to canvas activation or | See lesson |
| [Core owner tests must use in-repo synthetic fixtures](core-owner-tests-use-in-repo-synthetic-fixtures.md) | Adding or reviewing pytest owner tests that open `testdoc/` paths, customer WWT/MF4 files, or other gitignored local samples as required fixtures. | `rg -n testdoc/WWT tests`; skip-guarded optional smoke only |
| [Exercise The Real WWT To UltraView Boundary](codex-wwt-ultraview-real-boundary-test.md) | A WWT import change adds or modifies the projection from generated | See lesson |
| [View Restore Range And Ticks Need The Full Transaction](view-restore-range-and-ticks-need-full-transaction.md) | Changing TimeDomain View restore, overlay `set_tick_density()`, WWT `native_ticks`, or `_repin_overlay_channel_ticks()`. | See lesson |
| [Time Axis Widths Must Settle Before First Paint](overlay-right-axis-columns-need-post-tick-realize.md) | Single or overlay axes, tick labels, View restore, textWidth or PlotItem layout. | `test_subplot_left_axis_metrics.py`, `test_timedomain_mode_switch_empty_frame.py`, `TestOverlaySwitchGeometry` |
| [WWT Exact Bindings Must Not Pin Global Custom X](wwt-exact-binding-does-not-pin-global-custom-x.md) | Changing WWT View proposals, curve bindings, or the Inspector custom-X | See lesson |
| [WWT Initial Axis Groups Stay Ordinary And Editable](wwt-initial-axis-groups-stay-ordinary-editable.md) | Importing or restoring WWT-derived initial axis groups in the shared | See lesson |
| [Programmatic View Projection Is Not User Intent](programmatic-view-projection-is-not-user-intent.md) | Changing View restore/application, a widget model projected from | See lesson |
| [投影不得写回 View，每个编辑信号都要自己写入](readback-hides-missing-view-write.md) | 给分析页参数栏加控件或改信号，或想在切页、保存、计算前再读一遍控件。 | `pytest tests/ui/test_analysis_view_capture_gate.py tests/ui/test_source_rate_lifecycle.py` |
| [Translucent Popup Chrome Must Self-Paint](translucent-popup-chrome-must-self-paint.md) | Drawing inner frames or hover fills on a `Qt.Popup` with | See lesson |
| [Qt Inner Frame Needs Four Edge Paint Guards](qt-inner-frame-needs-four-edge-paint-guards.md) | Custom-painting an inner frame around an opaque scroll area or other | See lesson |
| [View Close Hover Requires Current Re-entry](view-close-hover-requires-current-reentry.md) | Changing a tab color-swatch hover action, current-View switching, or | See lesson |
| [Axis Adapter Range Commits Must Settle The Owner Envelope](axis-adapter-range-commit-must-settle-owner-envelope.md) | Changing a generic chart-options or axis-adapter path that mutates a | See lesson |
| [ViewTabBar Managed Overflow Has No Native Scroll Controls](viewtabbar-managed-overflow-no-native-scroll.md) | Changing ViewTabBar width budgeting, compact labels, or overflow | See lesson |
| [Binary Channel Type Before Float Cast](binary-channel-type-before-float-cast.md) | Changing mixed-type binary demultiplexing or investigating HEAD HDF invalid-value cast warnings. | See lesson |
| [Capture Skip Severity Follows Recovery Path](capture-skip-severity-follows-recovery-path.md) | Reducing UltraView capture warning noise or explaining a skipped preview. | See lesson |
| [Parented Qt Popup Move Needs Native Window](parented-qt-popup-move-needs-native-window.md) | Positioning a parented `Qt.Popup` with screen coordinates, especially | See lesson |
| [Analysis Time Preparation Preserves Original Source](analysis-time-preparation-preserves-original-source.md) | Changing analysis time reconstruction, sampling settings, original Plot timing, or effective-facts provenance. | See lesson |
| [Cursor Endpoints Need Unclipped Physical Legs](cursor-endpoints-need-unclipped-physical-legs.md) | Changing Custom-X dual-cursor statistics or endpoint differences. | See lesson |
| [Subplot Bottom Axis Role Must Release Height](subplot-bottom-axis-role-must-release-height.md) | Changing TimeDomain subplot bottom-axis role, selection-delta reuse, | See lesson |
| [Progress Repaint After Clear Paints An Empty Viewport](progress-repaint-after-clear-paints-empty-viewport.md) | Changing TimeDomain full rebuilds, `canvas.clear()`, `_update_compute_progress(process_events=True)`, or 分屏/叠加 mode switching through MainWindow. | See lesson |
| [Batch Header Surfaces Must Survive the Global QSS](codex-batch-header-surface-cascade.md) | Styling nested toolbar/method-row widgets or method button states. | See lesson |
| [Reparented Batch Controls Must Keep Run Locks and Guidance Ownership](codex-batch-reparented-controls-and-guidance-lifecycle.md) | Moving controls across Qt parents or adding validation-driven guidance. | See lesson |
| [Wrapped Hint Minimum Follows Current Width](wrapped-hint-minimum-follows-current-width.md) | A wrapped hint inside a nested form is intermittently compressed. | See lesson |
| [Clamp Hover Popup X Before Selecting Its Vertical Side](codex-hover-popup-horizontal-clamp-before-flip.md) | Anchored hover popups flicker near screen edges or in maximized windows. | See lesson |
| [悬停浮层锚点是整个触发控件](hover-popup-anchor-is-the-trigger-not-a-line.md) | 写或改 tooltip / 悬停卡片；提示盖住按钮或鼠标指针（常见于底部状态栏、最大化窗口）。 | `pytest tests/ui_kit/test_hover_placement.py tests/ui/test_glass_tooltip.py`；Cocoa `scripts/probe_ui_chrome.py tooltip` |
| [Preserve Initially Empty Shared Source Mappings](batch-preserve-empty-source-mapping.md) | A dialog retains a source mapping owned by the main window. | See lesson |
| [Batch First Show Must Settle Scrollbar Gutters](batch-first-show-scrollbar-settlement.md) | Changing Batch window startup or scroll-pane geometry. | See lesson |
| [Binary count fields keep official width and remaining-byte bounds](zfd-int32-count-before-allocate.md) | Reading a binary measurement format whose records declare a sample count, especially ZFD / ZFGE2 or any format that also has a historical marker-scan parser. | See lesson |
| [Hidden Form Fields Keep Payload Round-Trip](hidden-form-fields-keep-payload-roundtrip.md) | Hiding a Batch/Inspector form field because it is no longer applicable to the current method or mode. | See lesson |
| [Progress Label Must Account For Implicit QLabel Indent](progress-label-implicit-indent-clips-ink.md) | Changing progress label geometry, text budgets, masks, or QSS padding. | See lesson |
| [Analysis Line Ranges Use The Raw Valid Window](analysis-line-ranges-use-raw-valid-window.md) | Changing automatic FFT or heatmap-slice amplitude ranges, dB reference | See lesson |
| [Spectrum Plot-Body Pan Is X-Only](spectrum-plot-body-pan-is-x-only.md) | Changing FFT spectrum ViewBox pan/zoom, `_on_interactive_range_changed`, or `viewport_action_committed` axis detection. | See lesson |
| [Deferred Section Entry Shares The Render Gate](deferred-section-entry-shares-render-gate.md) | Scheduling a delayed Section replot or changing TimeRenderGate. | See lesson |
| [Toolbar Feedback Precedes Synchronous Mode Delivery](toolbar-feedback-precedes-sync-mode-delivery.md) | Changing Toolbar section selection, selection-indicator animation, or | See lesson |
| [Cursor geometry acceptance must inspect the painted document](cursor-layout-tests-must-use-painted-document.md) | Cursor rich-text layout, prototype-to-Qt implementation, or reports that aligned values are clipped. | See lesson |
| [Fractional Nice Steps Need Label Precision Independent Of Step Selection](fractional-nice-step-label-precision.md) | Formatting explicit 2.5-family ticks or changing common linear axis labels. | See lesson |
| [Candidate Metadata Matches Qt Storage](pyqt-ui/2026-09-16-candidate-metadata-matches-qt-storage.md) | QComboBox candidate no-op comparisons with None, empty labels, or QVariant values. | `tests/ui/test_searchable_combo.py` |
| [Overlay Paint Is Not Content Invalidation](overlay-paint-is-not-content-invalidation.md) | A translucent Qt overlay composites over a live chart, or a page-transition / cover widget watches the target's `QEvent.Paint`. | See lesson |
| [Layout-Derived X Titles Are Auto Origin](layout-derived-x-titles-are-auto-origin.md) | Constructing `CustomXAxisSpec` in a file or layout importer, especially WWT/WinWert ordinary channel X. | See lesson |
| [Time-domain drawing intent belongs only to ViewState](view-state-isolation-no-session-truth.md) | Changing time-domain co-axis merge/split, filter intent, channel color | See lesson |
| [Offscreen QDialog.exec Must Fail Fast](offscreen-qdialog-exec-must-fail-fast.md) | Combined UI pytest, `QDialog.exec_()`, preset load, confirmation boxes, or a session that appears stuck at a progress percentage. | See lesson |
| [Qt5 Coordinate Mapping Must Respect Widget Ancestry](qt5-mapto-descendant-native-crash.md) | Mapping QWidget coordinates into descendant widgets or QGraphicsView scenes, especially Pin geometry timers. | See lesson |
| [Pinned Axis Labels Must Commit Release And Share Outer Geometry](pinned-axis-label-release-and-outer-geometry.md) | Changing bottom pinned-cursor labels, their drag handling, or their | See lesson |
| [Pin layout queues current collection; tethers stay outside QWidget panels](pin-layout-queue-and-widget-tethers.md) | Changing pinned-panel layout timers, user-placed anchors, or | See lesson |
| [Empty Pin Replacement Must Clear Every Projection](empty-pin-replacement-must-clear-overlay.md) | Replacing a Pin collection, restoring a View/pane, or checking Pin cleanup. | See lesson |
| [Pin Consume Hides Live Items And Keeps Placement](pin-consume-hides-live-items-keep-placement.md) | Changing live-cursor consume after a successful Pin, `consume_live_cursor_pill`, or `_cursor_visible` / live InfiniteLine visibility. | See lesson |
| [Popup Trigger Hover Must Bind Each Entry](popup-trigger-hover-must-bind-each-entry.md) | Adding or changing a button that opens `QMenu.exec_`, `QMenu.popup`, | See lesson |
| [Cursor Close Chrome Needs Sibling Polish](cursor-close-chrome-needs-sibling-polish.md) | Changing cursor title actions, their role transitions, or button styling. | See lesson |
| [Build Logs Must Include Native And Frozen Child Diagnostics](codex-build-logs-retain-native-stderr.md) | Adding build transcripts or investigating a frozen Windows failure. | See lesson |
| [Preserve JSON Argument Boundaries Across Typed PowerShell Helpers](codex-powershell-json-native-argv.md) | Passing JSON-generated command arguments through a PowerShell helper. | See lesson |
| [Main Toolbar Chrome Belongs In The Mirrored Left Host](toolbar-mirrored-hosts-own-chrome.md) | Adding a label, chip, or other chrome to the main Analyzer toolbar, especially beside 打开 / 保存 / 批处理, or changing `_mode_zone_budget` / left-right mirroring. | See lesson |
| [QImage.bits() Views Are Not Stable Pixel Data](qimage-bits-numpy-view-needs-owned-copy.md) | Turning a `QImage` into a NumPy array for ink, colormap, or layout checks. | See lesson |
| [Batch Export Fonts Must Not Follow Screen DPI](batch-export-fonts-ignore-screen-dpi.md) | Changing Qt batch report titles, ticks, legends, stats cards, colorbars, or PNG export size. | See lesson |
| [Extension Production Boundaries Need Real Collaborators](extension-production-boundaries-need-real-collaborators.md) | Implementing or reviewing extension installation, native probes, and completion claims. | See lesson |
| [Windows Builders Must Probe Python Build Architecture](windows-builders-probe-python-architecture.md) | Adding automatic Python selection or chaining Windows packaging scripts. | See lesson |
| [Windows Build Validation Must Cover Every Delivery Profile](windows-build-validation-covers-every-profile.md) | Adding or changing a Windows build flavor, dependency profile, or parameterized build command. | See lesson |
| [ctypes Structure Definitions Must Keep Class Identity](ctypes-structures-keep-class-identity.md) | A ctypes structure is shared between function argtypes and native call sites. | See lesson |
| [Windows Extension Stores Need Long Path Handling](windows-extension-store-long-paths.md) | Installing or reading content-addressed extension packages on Windows. | See lesson |
| [Native Probe PYD Identity Is Package Scoped](native-probe-pyd-identity-is-package-scoped.md) | Auditing loaded native modules against base and extension manifests. | See lesson |
| [Native Probe Exit Can Leave Brief Windows File Contention](windows-native-probe-exit-file-contention.md) | Moving or deleting a verified native package immediately after a probe exits. | See lesson |
| [Pin View Restore Publishes One Frame](pin-view-restore-publishes-one-frame.md) | Changing time-domain View restore, pinned-cursor projection, or the page-transition accept path. | See lesson |
| [MF4 Shared Axis Repairs Non-Strict Time](mf4-shared-axis-repairs-non-strict-time.md) | Changing `DataLoader.load_mf4` or any shared-time alignment that | See lesson |
| [切换优化要验证复用和隐藏后的生命周期](switch-optimization-retained-hidden-lifecycle.md) | 修改页面保留揭示、AA 延后结算、隐藏预览或 GC 性能优化时。 | See lesson |
| [Set Ordinary Qt Tooltip Wake Delay Through The Application Style](qt-tooltip-wake-delay-is-style-controlled.md) | Changing the latency of ordinary QWidget tooltips in an app that | See lesson |
| [Splash Thread Dispatch Needs A Real GUI Receiver](splash-thread-dispatch-needs-real-gui-receiver.md) | Dispatching splash IPC state from a Python reader thread into Qt GUI callbacks, or changing splash-to-main-window handover. | See lesson |
| [Native glass needs a real backdrop and an opaque fallback](native-glass-needs-backdrop-and-opaque-fallback.md) | Translating an HTML glass prototype to Qt translucent panels. | See lesson |
| [Windows DWM Backdrop Can Fill Rounded Splash Corners](windows-dwm-backdrop-can-fill-rounded-splash-corners.md) | Adding a Windows system backdrop to a translucent, frameless Qt panel whose visible card is painted with rounded corners. | See lesson |
| [Empty Target Must Complete Its Page Transition](page-transition-empty-target-completion.md) | A chart transition holds the outgoing image while the destination may skip rendering because its selection is empty. | See lesson |
| [View Marker Must Follow The Child Strip Layout](view-marker-follows-child-layout.md) | A cached selection marker uses QTabBar tabRect while labels, tab count, or visible widths change. | See lesson |
| [Timeline Event Must Not Unpack Payload Event](timeline-event-must-not-unpack-payload-event.md) | Recording an external message into a tool timeline by unpacking that message as keyword arguments. | See lesson |
| [Release Pytest Item Pin Records After The Filter Check](pytest-item-pin-records-release-after-check.md) | Editing UI teardown or pin-filter bookkeeping when deleted Qt wrappers survive the next item. | See lesson |
| [Open macOS Help From a Browser-Readable Copy](macos-help-html-blank-under-downloads.md) | Opening bundled HTML help on macOS from a checkout under Downloads, Desktop, or Documents. | See lesson |
| [FRF live cursor publishes structured facts](frf-live-cursor-publishes-structured-facts.md) | Wiring an analysis cursor into the shared ChartStack pill, or changing full/mini labels for a domain whose rows are different quantities. | See lesson |
| [Parentless Popup Final Reference Can Break SIP Exit Iteration](parentless-popup-final-reference-can-break-sip-exit-iteration.md) | Changing cached parentless Qt popups, destroyed callbacks, or diagnosing crashes in cleanup_qobject / sip_api_visit_wrappers at interpreter exit. | See lesson |
| [Chart Options Restore Commits The Opening Snapshot](pyqt-ui/2026-09-25-chart-options-restore-commits-opening-snapshot.md) | Changing ChartOptionsDialog reset, apply, axis range, or color-scale commit. | See lesson |
| [Runtime Resources Must Survive Duplicate Cleaning](runtime-resources-must-survive-duplicate-cleaning.md) | Runtime resources disappear, the app loses its global styling, or a cleanup proposes deleting duplicate files inside a working repository. | See lesson |
| [FRF Faded Strokes Need Native Paint Profiling](frf-faded-strokes-need-native-paint-profiling.md) | FRF cursor or zoom stalls although curve antialiasing is already off. | See lesson |
| [Time Range Editors Preserve Unedited Physical Endpoints](time-range-editors-preserve-unedited-physical-endpoints.md) | Editing, restoring or validating physical time endpoints through rounded numeric widgets. | See lesson |
| [FRF Attempt Errors Do Not Block Request Recovery](frf-attempt-errors-do-not-block-request-recovery.md) | Changing FRF validation, retry, range correction, or View/pane projection. | See lesson |
| [Qt Test Input State Survives Failed Widget Tests](qt-test-input-state-survives-failed-widget-tests.md) | Hover or pin tests pass alone but fail later in a shared QApplication. | See lesson |
| [Channel Menu Actions Follow Target Cardinality](channel-menu-actions-follow-target-cardinality.md) | Adding or changing channel-tree context-menu actions. | See lesson |
| [Pin tests must cover real creation and source roles](pin-tests-must-cover-real-creation-and-source-roles.md) | Adding Pin support to an analysis canvas or changing its sampling/identity adapter. | See lesson |
| [热图色阶必须从所属请求及稳定参考基准推导](heatmap-color-request-reference-anchor.md) | 手动热图色阶随 View 切换、reference、分屏锁定、保存或图表还原发生改变。 | See lesson |
| [Cursor Readouts Need Sequence Geometry Contracts](cursor-readouts-need-sequence-geometry-contract.md) | Changing cursor title wrapping, value-driven card size, visible-row fitting, pin placement, or tether publication. | See lesson |
| [Commit validated editor input before switching its state owner](analysis-editors-commit-before-binding-snapshot.md) | Changing analysis View focus, saving projects, wiring focus-out-only parameter editors, or changing a button's focus policy. | See lesson |
| [Cache availability does not authorize result publication](analysis-cache-is-not-result-publication-authority.md) | Changing analysis parameter signals, cache restoration, display-only callbacks, project restoration, or asynchronous result admission. | See lesson |
| [Comparison tabs project remembered relations through production wiring](comparison-tabs-project-remembered-relations.md) | Changing analysis View navigation, comparison focus, or half-color tab indicators. | See lesson |
| [Result cache tokens must be unique across canvases](result-cache-tokens-must-be-unique-across-canvases.md) | Caching transformed results that can move between host, peer, or restored canvases. | See lesson |
| [Heatmap Natural Window Comes From The Current Matrix](heatmap-natural-window-from-current-matrix.md) | Changing automatic heatmap color windows, view switching, or split color-scale lock. | See lesson |
| [Ending A Comparison Must Reproject The Surviving View](comparison-implicit-end-reprojects-host.md) | Deleting a comparison peer, closing other views, or closing all files while a peer holds focus. | See lesson |
| [Analysis Log Ranges Are Engineering Values](analysis-log-scale-engineering-range.md) | Changing FFT or spectrum log scale, `plot_spectra`, or chart-options range apply. | See lesson |
| [Expression Functions Must Reject NumPy Output Arguments](expression-functions-reject-numpy-output-arguments.md) | Adding expression validation, trial evaluation, or functions backed by NumPy. | See lesson |
| [Partial Imports Preserve Identity And Sample Gaps](partial-import-must-preserve-identity-and-sample-gaps.md) | Relaxing file-import rejection or carrying partial-import diagnostics through GUI, project reload, or Batch. | See lesson |
| [Qt Canvas Callbacks Need Receiver Lifetime](qt-canvas-callbacks-need-receiver-lifetime.md) | Connecting canvas signals to a QObject owner that can be destroyed first, especially with `partial(bound_method, key)` or during cyclic GC. | See lesson |
| [Unowned Test Canvases Can Steal Later Mouse Events](unowned-test-canvases-can-steal-later-mouse-events.md) | Hover or pin tests pass alone but fail in a shared QApplication although widgetAt, active window, style, and mouse buttons look correct. | See lesson |
| [Project Restore Matches Split Sources By Group Identity](project-restore-matches-split-sources-by-group-identity.md) | Restoring split sources, including a last MAT pair with disjoint channels. | See lesson |
| [Project Replay Validates Evidence And Recovers Generations](project-replay-validates-evidence-and-recovers-generations.md) | Changing recipe replay, source-matching evidence, or cleanup of failed channel references. | See lesson |
| [Import safety needs numeric oracles and allocation admission](import-native-safety-needs-numeric-oracles-and-admission.md) | Changing binary readers, array expansion, native dependencies, import isolation or resource limits. | See lesson |
| [Application-owned supervisors need weak host references](application-owned-supervisors-need-weak-host-references.md) | A Qt task supervisor outlives its window or tab so a running QThread can finish safely. | See lesson |
| [Windows Build Preflight Must Resolve Repository Imports](windows-build-preflight-independent-of-cwd.md) | Adding Python import probes to Windows BAT/PowerShell builders. | See lesson |
| [Dialog Size Guards Must Respect Window Purpose](dialog-size-guards-must-respect-window-purpose.md) | Changing shared top-level window minimum sizes, degenerate-plan rejection, or native frame correction. | See lesson |
| [Qt Absence Probes Run Before Session Teardown](qt-test-absence-probes-run-before-session-teardown.md) | Testing that static pytest nodes do not create QApplication or other session-owned resources. | See lesson |
| [Windows Reader Wheel Validates Target Compiler](windows-reader-wheel-validates-target-compiler.md) | Changing the Windows source build of a Python extension or its packaging entry. | See lesson |
| [Table Imports Validate Physical Column Boundaries](tabular-import-validates-physical-column-boundaries.md) | Changing table layout detection, header slicing, unit mapping, or partial-import recovery. | See lesson |
| [Probe pure-Python dependency fixes at runtime](probe-pure-python-dependency-fixes-at-runtime.md) | Shipping a small pure-Python dependency correction after verifying the official wheel contains the necessary native fixes. | See lesson |
| [Live Cursor Arrows Respect Focused Pin Labels](live-cursor-arrows-respect-focused-pin-labels.md) | Adding application-level shortcuts that share keys with controls on a chart. | See lesson |
| [时域游标复用同一取点入口](cursor-sampling-one-entry.md) | 改时域游标读数、吸附、键盘步进、A/B 空心圆或 Pin 求值。 | `.venv/bin/python -m pytest tests/ui/test_cursor_sampling_single_entry.py` |
| [Calibrate analysis gates on real files](analysis-gate-calibrate-on-real-files.md) | Adding or tightening a refusal tolerance in front of a filter or analysis, especially one copied from another validator. | `scripts/probe_time_filter_clock.py testdoc`; `pytest tests/test_analysis_signal_prepare.py tests/test_batch_preprocess.py` |
| [Estimate Fs as the mean rate, not the median interval](analysis-fs-estimate-mean-not-median.md) | Computing a sampling rate from a time column, or rebuilding an analysis axis as `arange(n) / fs`. | `pytest tests/test_sampling_estimate.py tests/test_file_data_time_axis.py tests/test_batch_compute_time_axis.py` |
| [Test-built MainWindow must be handed to qtbot](test-mainwindow-must-be-owned.md) | Writing a UI test that builds `MainWindow()`, or a main suite that slows down the further it runs (native sample in `setStyle`/`setStyleSheet`). | `pytest tests/ui/test_qt_fixture_lifecycle.py -k main_window` |
| [A slot that runs on a worker QThread must be @pyqtSlot](qthread-started-slot-must-be-pyqtslot.md) | Connecting `QThread.started` to a method of a `moveToThread` worker, or a segfault/Bus error inside `QObject.sender()` after parallel analysis jobs. | `pytest tests/ui/test_analysis_worker.py tests/ui/test_analysis_jobs.py -k 'meta_slot or global_sender'` |
| [A deferred job's prepare failure settles one item, never the queue](analysis-job-prepare-failure-settles-one-item.md) | Adding a `DeferredAnalysisJob` builder or touching `AnalysisJobService._start_next`; a section whose progress never closes after one bad item. | `pytest tests/ui/test_analysis_jobs.py -k prepare_programming_error` |
| [FFmpeg 探测拒收严格周期 WAV](import-ffmpeg-probe-periodic-wav.md) | 改音频导入、升级 `av`/FFmpeg，或音频导入报 `EOFError`/`InvalidDataError` 而文件本身完好。 | `.venv/bin/python -m pytest tests/test_audio_loader.py -q` |
| [pytest 9.2 approx 不接受嵌套](test-pytest-approx-no-nested.md) | 写嵌套数值比较，或升级 pytest 后一批用例报 `approx() does not support nested data structures`。 | `.venv/bin/python -m pytest tests/test_approx_nested_helper.py -q` |
| [别全局 patch time.sleep](test-global-sleep-patch-catches-daemon-threads.md) | 用例 monkeypatch `time.sleep` 计数停顿，或只在 `run_test_gate` 全量里偶发红、spy 里堆满相同小数值。 | `.venv/bin/python -m pytest tests/test_extension_transaction.py tests/test_run_test_gate.py -q -k 'contention or stack_watcher'` |
| [Curve reduction keeps recorded gaps](curve-reduction-keeps-recorded-gaps.md) | Changing display reduction or adding a `build_envelope` consumer; a chart draws a slope across missing data. | `.venv/bin/python -m pytest tests/test_signal_envelope.py -q` |
| [时域曲线声明测量点来源](time-cursor-sample-provenance.md) | 导入格式把多路数据对齐到共轴，或计算曲线进入时域画布。 | See lesson |
| [时域分屏占位行与布局清理恢复](time-subplot-placeholder-reuse-and-layout-clear.md) | 改时域分屏增量复用、占位行或 `TimeDomainCanvasPG.clear()` 布局清理；用户报取消勾选/切 View/关文件后残图。 | `.venv/bin/python -m pytest tests/ui/test_pg_timedomain_canvas.py -q -k 'TestSubplotPlaceholderReuseGate or TestLayoutClearRecovery'` |
| [CAN 向量化解码的补齐要盖住 DBC 报文长度](can-decode-strided-view-pad-covers-record-width.md) | 改 `can_decode` 的 payload 补齐或 `_MessageFrames` 记录视图；向量化 CAN 解码报 `strides is incompatible` 或 `IndexError`。 | `.venv/bin/python -m pytest tests/test_can_decode.py -q -k padding` |
| [Windows 上 open() 的拒绝访问没有 winerror](windows-open-access-denied-has-no-winerror.md) | 读别的进程用 `os.replace` 发布的握手文件，并区分短暂冲突与真错误。 | `.venv/bin/python -m pytest tests/test_import_process.py -q -k "crt_access or unrelated_permission"` |
| [候命读取器显式预载解析依赖](import-prewarm-lazy-import-silently-unwarms.md) | 把导入器模块顶层依赖改成惰性导入，或修改候命进程的预热范围。 | See lesson |
| [候命资源没赶上就丢弃，慢机器上等于没有候命](import-idle-reader-waits-while-preparing.md) | 新增或修改候命进程、预热、预加载缓存的领取规则；“Mac 很快、Windows 不快”的打开速度反馈。 | `.venv/bin/python -m pytest tests/test_import_process.py tests/ui/test_import_coordinator.py -q -k "during_preparation or ends_at_once or being_reaped"` |
| [连续服务多个请求的进程，交接处有两处新竞争](import-resident-reader-handoff-races.md) | 让工作进程连续处理多个请求，或修改常驻读取进程的领取、完成判据、更换顺序；坏文件之后紧跟的好文件失败；Windows 上刚发布的握手文件拒绝访问。 | `.venv/bin/python -m pytest tests/test_resident_reader.py -q -k "refus or unavailable_before or still_leaving or another_request or diagnostics_of_one"` |
| [ARM 虚拟机上导出的锁文件会漏掉 AMD64 专有依赖](windows-build-lock-needs-amd64-export.md) | 重新导出 `requirements-windows-build.lock`，或 Windows 打包停在版本锁检查。 | `tests/test_import_packaging.py` |
| [共用构建环境的检查范围要跟着打包版本走](windows-shared-build-env-check-matches-flavor.md) | 某个 Windows 包不再安装某个依赖，或 Lite 停在版本锁检查。 | `tests/test_import_packaging.py` |
| [对比两份代码的导入性能时，读取进程跟着当前目录走](import-benchmark-worker-follows-cwd.md) | 用两份源码（工作树、git archive 副本）对比导入耗时、内存或结果。 | 对照脚本先切到该副本根目录，并核对 worker_timings_ms 分项按改动方向分开 |
| [多份 DBC 逐个解析、按帧身份建索引](can-dbc-parse-files-separately-key-by-frame.md) | 改 DBC 装载、CAN 探测/解码分组或帧读取；选多份 DBC 报 `Incompatible DBC attribute definition` 或「内部错误」；升级 cantools。 | `.venv/bin/python -m pytest tests/test_can_multi_dbc.py -q` |
| [CAN 日志别用逐帧 Python 对象](can-log-no-per-frame-python-objects.md) | 改 BLF / CANoe ASC 读帧、DBC 探测或解码，或新增把帧交给另一个进程 / 阶段的路径。 | `.venv/bin/python -m pytest tests/test_can_columns.py tests/test_can_decode.py tests/test_blf_loader.py -q` |
| [worker 回调按逐行调用设计，预算明细有界](import-worker-hot-callbacks-and-bounded-ledger.md) | 改 `import_worker` 的 `cancel_check`/`progress`、给 reader 加逐行回调、改 `ImportBudget.reserve` 明细；预算拒绝却报 `internal_error`/「导入结果描述超过上限」。 | `.venv/bin/python -m pytest tests/test_import_process.py tests/test_import_limits.py -q -k "cancel_poll or hot_loop or many_charges or ledger or refused_item"` |
| [解压与预读按声明大小封顶](import-inflate-capped-by-declared-size.md) | 改 BLF 等容器格式的解压、预读线程池或批大小；新增先解压再解析的 reader。 | `.venv/bin/python -m pytest tests/test_can_columns.py -q -k "declared or declaring or read_ahead"` |
| [导入账本不等于进程占用](import-ledger-is-not-resident-size.md) | 降低导入记账或预估、改分块拼接、改预检放行条件，或让常驻读取进程跨请求保留数据。 | `.venv/bin/python -m pytest tests/test_can_columns.py tests/test_import_limits.py tests/ui/test_blf_open.py -q -k "pages or whole_process or outgrow"` |
| [测试替身不能吞掉缝里的真实计算](ui-test-stub-must-not-swallow-the-seam.md) | 给对话框/文件选择器写 monkeypatch 替身，或新增「构造对话框 + exec_」的缝方法；真实窗口报错而测试全绿。 | `.venv/bin/python -m pytest tests/ui/test_dbc_choice_dialog.py -q -k real_dialog_seam` |
| [Size Qt Scroll Content After Deferred Layout](qt-scroll-content-after-deferred-layout.md) | A Qt scroll panel rebuilds its children and caps its height. | See lesson |
| [Compact QSS Link Button Clips CJK](qss-compact-link-button-clips-cjk.md) | 无边框紧凑文字按钮（复制/展开/添加文件）或省略名称后跟标签的行。 | `rg -n 'DbcChoiceConflictAction' -A3 mf4_analyzer/ui_kit/style.qss`; 原生平台 `grab()` 截图放大核对 |
| [单例 Toast 循环连发只剩最后一条](single-toast-loop-shows-only-the-last-notice.md) | 一次操作要报告多条提示、在循环里调 `toast()`，或两个出口可能报告同一对象（导入诊断、WWT 布局结果）。 | `.venv/bin/python -m pytest tests/ui/test_import_diagnostics.py tests/ui/test_project_session.py -q -k "notice or reports or warns_once"` |
| [Heatmap Slice Readout Must Fit Its Visible Column](heatmap-slice-readout-measures-content.md) | Changing the FFT-vs-Time or Order fixed-coordinate readout, its font, or the shared colorbar column. | See lesson |
| [QSS 检查要覆盖带模板键的基础规则](qss-tokenized-rule-coverage.md) | 新增或修改 QSS 规则解析、样式契约测试时。 | `pytest tests/ui_kit/test_combo_corner_radius.py` |
| [局部 QSS 叠层不能重写主题已管的状态](qss-local-overlay-forks-theme-state.md) | 给控件加局部 `setStyleSheet` 叠层（动画、选中板），同一状态已由主题键取色时。 | `pytest tests/ui/test_batch_header_render.py`；替代色 Cocoa 重拍 |
| [Qt 字形探针用局部底色或同布局差分](qt-glyph-probes-compare-local-background.md) | 修改 Qt 截图中对文字范围、下拉箭头或步进器字形的自动判定。 | See lesson |
| [Refresh Widget-Owned Caches When The Theme Changes](theme-repaint-widget-caches.md) | A theme change affects a custom painter, a palette, or a pre-rendered image. | See lesson |
| [跟主题的图标必须惰性取色](theme-icons-follow-the-switch.md) | 新增或修改用主题色上色的 `qta.icon` / `Icons.x(color)` / 缓存 QIcon。 | `pytest tests/ui_kit/test_themed_icon_sites.py -q` |
| [禁用图标的颜色取自主题，不取自当前 QPalette](disabled-icon-color-from-theme-not-palette.md) | 禁用按钮看起来是空的，或者在切换主题的过程中生成图标、读取 `QApplication.palette()`。 | `pytest tests/ui_kit/test_themed_icon_sites.py -q` |
| [标题栏和窗口边框归操作系统](theme-native-frame-is-os-owned.md) | 深色主题下标题栏/对话框外框不变暗；新增顶层窗口类型；Windows/macOS 外观验收。 | `pytest tests/ui_kit/test_native_window.py -q`；真机 `scripts/probe_native_frame.py` |
| [整窗 repolish 期间持有控件包装](qt-hold-wrappers-across-bulk-repolish.md) | 对整个应用 `setStyleSheet`/`setPalette`/`setStyle`，或主题切换、全局样式变更慢。 | `rg -n 'widgets = app.allWidgets\(\)' mf4_analyzer/ui_kit/theme_runtime.py`；Cocoa A/B 计时 |
| [CAN Probe and Decode Bind the DBC Bytes](can-dbc-probe-decode-content-binding.md) | Changing DBC content checks across probes, decodes, shared log selection or project restore. | See lesson |
| [Time-domain preview measurements must include the first grab](timedomain-preview-cold-and-warm-grabs.md) | Changing preview, transition capture, or native pen restoration on time plots. | See lesson |
| [Selection Feedback After Blocked Qt Paint](selection-feedback-after-blocked-qt-paint.md) | Changing an exclusive selector that also triggers synchronous layout or plot work. | See lesson |
| [时域切换时避免逐列复制文件元数据](pandas-attrs-time-view-column-reads.md) | 修改共享时间轴的批量取列、时域绘图或 UltraView 数据签名。 | See lesson |
| [Probe Native Windows Archive Support](windows-probe-native-archive-format.md) | Changing archive creation or tool discovery in Windows packaging. | See lesson |
| [用实际轴栏判定滚轮位置](pyqtgraph-axis-wheel-hit-area.md) | 修改 pyqtgraph 轴栏命中区域或编写轴旁滚轮测试。 | See lesson |
| [Preserve the BLF memory floor across retries](blf-recheck-memory-floor.md) | Updating BLF memory estimates, retries or worker admission. | See lesson |
| [Consume each borrowed MDF fragment before advancing](mdf-fragments-consume-before-advance.md) | Assembling records across fragments from asammdf or another native reader with reusable decode buffers. | See lesson |
| [Verify Import Eligibility in the Delivered Windows Archive](windows-verify-delivered-import-eligibility.md) | Handing off a Windows build after enabling guarded import for a format. | See lesson |
| [批处理续跑要核对实际计算参数和派生通道时钟](batch-resume-effective-inputs.md) | 修改批处理参数换算、派生通道采样或清单复用条件。 | See lesson |
| [Cocoa 上按实际启动顺序核对 Qt 底层样式与布局](cocoa-proxy-style-after-qss.md) | 改动全局 QSS、提示样式代理、紧凑复选框或可收缩表单字段。 | See lesson |
| [Qt 标签适配必须收敛，换挂控件要检查首帧](qt-view-rail-layout-convergence.md) | 调整底部 View 标签、比较按钮、提示栏换挂或切页时的布局。 | See lesson |
| [Preserve analysis pane ownership through structural changes](analysis-pane-focus-during-structural-changes.md) | Changing split removal, comparison focus routing, file membership or pane-local drafts. | See lesson |
| [Heatmap job ownership during queueing and project close](heatmap-session-and-queued-work.md) | Changing queued heatmap admission, progress ownership or session teardown. | See lesson |
| [Pixel scrolling in nested Qt item views](qt-item-view-pixel-wheel.md) | Adding a scrollable list or table inside an Inspector or read-only dialog. | See lesson |
| [Preserve physical coordinates when restoring linked analysis panes](analysis-linked-view-restoration.md) | Changing analysis split or comparison axis links, tab restoration, or viewport capture. | See lesson |
| [共享取消按钮只作用于按下时显示的任务](analysis-cancel-follows-displayed-run.md) | 多窗格共用进度条、切换取消目标或作废一组排队任务。 | See lesson |
| [采样率属于窗格来源，不属于 View](pane-sampling-rate-not-on-view.md) | 修改分屏分析参数、Fs 栏、缓存键，或把当前分析带入批处理。 | `pytest tests/ui/test_order_pane_sampling_rate.py` |
| [不要让 Python 的 QObject 在工作线程里销毁](qobject-destroyed-on-worker-thread-deadlock.md) | 改后台任务的线程收尾，或计算结束时界面偶发卡死且 CPU 几乎为 0。 | `pytest tests/ui/test_analysis_jobs.py` |
| [Time panes follow the displayed View object](time-view-ownership-follows-object.md) | Changing time pane binding, shared control capture, file close or tab mutations. | See lesson |
| [Notify the scene before changing a live TextItem's bounds](pg-textitem-geometry-before-edit.md) | Eliding scene-level pyqtgraph badges or diagnosing a native crash during pane repaint. | See lesson |
| [对比窗格拆除前解除固定游标绑定](analysis-peer-retire-before-detach.md) | 关闭分析对比、拆除窗格或修改固定游标的定时布局。 | See lesson |
| [空窗格清除所有可能写回的来源](analysis-empty-pane-preview.md) | 修改频谱来源选择、窗格投射或工程重存。 | See lesson |
| [离开页面后再返回验证切片画质](slice-quality-roundtrip.md) | 优化时频或阶次切片转场拍图。 | See lesson |
| [Inspector 要测当前页滚动范围和控件可见区域](inspector-current-page-geometry.md) | 分析面板切页、堆叠字段、长名称摘要或高精度时间输入的布局变化。 | See lesson |
| [频响切换输出保留原始频率落点](frf-overlay-physical-cursor-anchors.md) | 修改多输出频响游标、显隐、焦点、读数及固定取值。 | See lesson |
| [工具栏自动生成的按钮要保留 Python 主题绑定](qt-toolbar-action-wrapper-theme.md) | 给 Qt 生成的工具按钮附加 Python 状态，或切换主题后首次进入页面仍有旧色。 | See lesson |
| [Check both layouts and every live pane on section return](multi-pane-section-reveal.md) | Changing section navigation, retained comparisons, transition masks or post-paint quality. | See lesson |
| [时域曲线、游标与重绘依据须共享一次横轴决策](time-plot-axis-frame.md) | 修改绘图进度、横轴应用、延迟激活 View 或时域数据组装。 | See lesson |
| [Qt 子控件只恢复自己暂停的更新](inherited-qt-update-suppression.md) | 在父页面暂停更新期间重绘、复用或重新挂载子画布。 | See lesson |
| [异步导入须核对接收对象与工程恢复终态](import-target-and-interrupted-restore.md) | 修改导入排队、View 原位替换、工程恢复中断或延迟关窗。 | See lesson |
| [计算曲线读数与折返统计保留采集记录身份](cursor-record-identity.md) | 改动计算曲线、时间平移、原生游标或自定义 X 分支统计。 | See lesson |
| [导入回滚先撤销本次全部来源](import-rollback-before-cache-cleanup.md) | 修改多来源注册、展示、缓存清理或失败后的工程保存。 | See lesson |
| [Check the chart and its identifying controls in the same frame](chart-controls-commit-together.md) | Changing View navigation, section screenshots or deferred plot mounting. | See lesson |
| [回时域要查短暂尺寸变化和抗锯齿重复绘制](time-return-aa-resize.md) | 修改时域底栏、页面挂载顺序、尺寸收敛或画质恢复。 | See lesson |
| [频谱页卡顿先按行拆开量，慢的可能是预览行](fft-preview-aa-cost.md) | 频谱页首次计算或切入卡顿，或把时域绘制优化搬到别的画布。 | `pytest tests/ui/test_time_tiled_aa.py -k fft_preview` |
| [WWT 游标和固定读数按可见曲线的 X 记录取单位](wwt-visible-x-cursor-context.md) | 调整 WWT 绑定、曲线显隐、子图行组装或游标取值时。 | See lesson |
| [FFT 预览取点与复位跟随底图当前绑定](fft-preview-bound-samples.md) | 调整 FFT 预览换源、Home、命中、标注恢复或包络绘制时。 | See lesson |
| [MF4 批读须核对分片实际覆盖范围](mf4-select-check-fragment-coverage.md) | 变更 MDF.select、分片读取、批读回退或复核 asammdf 新版本时。 | See lesson |
| [频谱预览缩放后按最终文字位置检查 Y 轴重叠](fft-preview-y-tick-resize.md) | 调整频谱预览分隔条、共享 Y 轴刻度或端点文字位置。 | See lesson |
| [曲线标注要按实际鼠标路径和事件限流验证](curve-hover-real-mouse-path.md) | 调整悬停预览、单击与拖动判定、场景事件优先级时。 | See lesson |
| [独立通道按原始选区确定分析时钟](native-analysis-clock-selection.md) | 修改采样率判定、原生 MF4、时间平移、滤波、分析预览或批处理取数。 | See lesson |
| [绘图前后的辅助步骤也要支持多采样率来源](native-side-paths-read-legacy-table.md) | 修改绘图前的估算、确认、标签或统计，或其中读取 `fd.data` / `fd.time_array`。 | `pytest tests/ui/test_plot_risk.py tests/ui/test_native_overlay_switch.py` |
| [时域分屏行高变化与滚动缓存](subplot-height-and-scroll-cache.md) | 调整每屏张数、预览回滚或排查高分屏纵向滚动慢帧。 | See lesson |
| [并排 View 进出时检查首次重绘](comparison-tab-first-paint.md) | 调整分析页并排布局、重挂 QSplitter 或排查 View 标签切换闪帧。 | See lesson |
| [Verify the next calculation and export after closing a source](source-close-downstream-results.md) | Changing source removal, automatic file activation, or shared plot reset. | See lesson |
| [频谱选源要保留实时预览和视窗](fft-preview-selection-preserves-viewport.md) | 改频谱点击、时域预览叠加轴、换左轴或高亮缓存。 | See lesson |
| [分析图首帧轴宽与标题全文](codex-analysis-grid-first-frame.md) | 修改频谱、时频、阶次的轴宽、标题、刻度或切页布局。 | See lesson |
| [Windows 边框拖动要分开测控件位置、屏幕像素和响应](windows-resize-screen-vs-geometry.md) | 修改原生缩放、时域视口刷新，或排查拖动窗口时文字重影。 | See lesson |
| [Windows 应用级事件过滤器要在退出清理前卸载](windows-qt-filter-exit.md) | 调整 Windows 全局事件分发、退出顺序或调查关闭时的 0xc0000005。 | See lesson |
| [拖动往返要核对起点坐标和实际内容位置](qt-drag-roundtrip-geometry.md) | 排查分隔条、分屏滚动或边框缩放后的位置漂移。 | See lesson |
| [Windows 边框拖动结束后要等最终几何再结算](windows-resize-escape-final-geometry.md) | 修改 Windows 缩放结束信号、冻结解除或画布结算时。 | See lesson |
| [分带裁剪要使用控件内的设备像素](tiled-stroke-device-coordinates.md) | 将缓存位图的分带描边用于嵌套视口、无缓存曲线或不同 DPR。 | See lesson |
| [主窗缩放时检查固定面板的首帧和中途位移](pinned-panel-resize-first-paint.md) | 修改固定游标面板定位、可用区域或异步重排，或排查主窗边框拖动时的面板抖动。 | See lesson |
| [跟图移动的控件要在图重绘的同一帧定位](plot-following-widget-same-frame.md) | 给图叠加独立控件、在缩放或平移路径里用 0 ms 计时器定位，或排查拖动窗口时标签、按钮、浮层抖动。 | See lesson |
| [固定按钮旁边必须保留不能执行的原因](pinned-action-keeps-its-reason.md) | 把按钮移出滚动区，或点击可能因别处的字段被拒绝。 | See lesson |
| [Table header keeps its pre-name QSS rules](qss-table-header-keeps-pre-name-rules.md) | Styling `QTableWidget#name QHeaderView::section`, or naming a widget after it was polished. | `.venv/bin/python -m pytest tests/ui/test_heatmap_selection_dialog.py -q` |
| [UltraView Release Before Editor Commit](ultraview-release-before-editor-commit.md) | Changing pointer cancellation or text and sticky draft handling in UltraView. | See lesson |
| [Protect View Ranges During Outgoing Capture](ultraview-outgoing-range-ownership.md) | Flushing an outgoing time canvas or temporarily visiting a View to capture a preview. | See lesson |
| [Keep Scrollable Flyout Backgrounds Visible](ultraview-scroll-flyout-background.md) | Installing or replacing transparent scroll content over a painted rounded surface. | See lesson |
| [Match UltraView editor and painted text scaling](ultraview-author-text-scale.md) | Editing the placement or styling of text on a zoomable Board. | See lesson |
| [Test UltraView Overlap Through the Card Image](ultraview-test-overlap-on-card-child.md) | Changing component selection, hover, or drag over a free-grid card. | See lesson |
| [Repaint chart strokes at the export density](qt-chart-export-bypass-screen-caches.md) | Changing chart copy, PNG export, render density or screen curve caches. | See lesson |
| [UltraView 刷新时保留旧分组的父控件](ultraview-retired-library-group-queued-show.md) | View 库增删卡片、连续搜索，或同一轮事件内重复替换布局中的控件。 | See lesson |
| [页面着色按按钮的逻辑尺寸请求图标](page-accent-request-logical-icon-size.md) | 高分屏上图标变小、外框正常，或修改页面着色与主题图标绘制。 | See lesson |
| [普通下拉框要核对非首项的弹出位置](combo-popup-anchor-selected-row.md) | 调整下拉列表的弹出方向、样式或窗口顶部的文件选择器。 | See lesson |
| [模板撤销要覆盖首次显示后的默认值](view-template-undo-after-initial-projection.md) | 按 View 的前后快照决定能否撤销，尤其是懒绘制和 Windows 延迟激活。 | See lesson |
| [区分本机历史配置和外部模板的限制](local-migration-and-portable-template-limits.md) | 迁移本机配置、复用导入校验或新增可选设置。 | See lesson |
| [在滚动区布局完成后检查控件边界](view-template-scroll-viewport-geometry.md) | Qt 滚动区域内有固定宽度下拉框，或需要按可见宽度切换布局。 | See lesson |
| [曲线还在图上时缓存可能已清空](canvas-flags-cleared-while-curves-stay.md) | 从画布读取已画曲线，或新增依赖按通道缓存的功能。 | See lesson |
| [整份写入 QSettings 前先重读](qsettings-whole-document-needs-reload.md) | 把列表或整份 JSON 存进一个 QSettings 键，启动时读入、之后整份写回。 | See lesson |
| [列表重建后把键盘焦点还给原操作对象](view-template-rebuild-keyboard-focus.md) | 点击或按键会重建列表，且同一窗口内多个控件都处理 Delete。 | See lesson |
| [表格 `::item` 的内边距会缩小单元格控件](qss-item-padding-shrinks-cell-widgets.md) | 表格样式写了 `::item { padding }`，又用 `setCellWidget` 放按钮。 | See lesson |
| [Windows 开窗闪白要检查最外层窗口的首次绘制](windows-dialog-client-first-paint.md) | Windows 打开面板先闪白，或增加带原生边框的对话框和工具窗口。 | See lesson |
| [平移曲线时分别保留指定范围和相机范围](time-alignment-redraw-preserves-range-and-camera.md) | 时域图因对齐、微调或撤销而重建坐标轴。 | See lesson |
| [撤销提示条要随下一步操作收起](undo-toast-must-end-with-the-next-operation.md) | 用提示条提供撤销，或照 HTML 原型实现界面。 | `.venv/bin/python -m pytest tests/ui/test_time_align_flow.py -q -k "undo_offer or newer_message or bottom_bar"` |
| [ASC 兼容要核对原始字节和尾字段](asc-frame-boundaries.md) | 调整 ASC 报文字段顺序、长度、截断、事件判定或兼容性时。 | See lesson |
| [Qt 5 选中态要核对实际字重和相邻按钮位置](qt5-checked-font-and-geometry.md) | 分段按钮选中后加粗，或为工具栏添加分组背景。 | See lesson |
| [相同色值也要保留手动配色记录](chart-color-override-provenance.md) | 修改文件默认色、FFT 图表选项、预览右轴选色或主题配色。 | See lesson |
| [数值编辑要验证主窗口逐键回填](inspector-spinbox-draft-and-projection.md) | 数字控件触发重绘且绘制结果会写回输入框。 | See lesson |
| [派生通道复用时保留上游断点和时钟身份](preserve-derived-clock-segments.md) | 修改派生通道的逐点计算、独立时钟、跨钟配方或工程迁移。 | See lesson |

## Selection Rules

- Use keywords, file paths, failing test names, and user prompt terms to select
  at most 1-5 relevant lessons.
- Prefer lessons with executable checks over prose-only lessons.
- If a task creates a new durable rule, add or update one lesson and update this
  table.
