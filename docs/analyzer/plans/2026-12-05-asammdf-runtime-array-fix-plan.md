# asammdf 补丁瘦身：自编译 wheel → 官方 wheel + 运行时步长修正

- 日期：2026-12-05
- 状态：**T0–T5 已实施，Windows Full/Lite 冻结读取验证通过**
- 取代：`2026-11-17-import-native-crash-and-resource-hardening-plan.md` §T1 的「维护 wheel」路线（该文件是历史记录，不回改）
- 相关：`tools/dependency_patches/asammdf/README.md` · `mf4_analyzer/io/mdf_reader.py` · `tests/test_mdf_reader_safety.py` · `tests/test_import_packaging.py`

## 执行记录（2026-12-05）

- 采用 D1 的运行时告警与独立步长校验，以及 D3 保留 `0001-array-strides.patch` 和说明的方案。T6 待另行授权。
- macOS 环境恢复后 `pip check` 无冲突。MF4 与导入边界检查 160 通过。审核工具、构建契约等检查 69 通过、13 跳过。
- W04 和 yaundi 在 macOS 前台分别通过默认公共轴和多采样率导入。多采样率下，broker 和主窗口的 W04 800 项、yaundi 144 项原始数组值全部与直接解码的记录字节一致。独立检查脚本位于 `scripts/verify_mf4_array_oracle.py`。
- 当前父子进程握手的校验对象是扩展组件身份。asammdf 版本、审核状态和探针结果进入 worker 的导入诊断与构建预检。用隔离安装的官方 8.8.32 验证了未审核版本告警和 W04 导入。
- Windows 11 的 Parallels 客体会话未能建立，冷启动返回 `Operation canceled`。Lite 完整构建及冻包导入、Windows C 读取器测试、Full 和 Modular 实机预检均待验收。


### 合并前复核（2026-12-05）

- macOS 相关用例 157 通过，13 跳过，`pip check` 无冲突。W04 的 800 个原始数组值和 yaundi 的 144 个原始数组值与独立记录解码逐项一致。
- Windows 11 ARM64 虚拟机上的 x64 Python 通过 19 项原生读取及数组测试。严格预检确认官方 8.8.35 已审核并需要运行时修正。
- 复用 [HEAD HDF 验证中的 Full/Lite EXE](../verify/2026-12-05-head-hdf-import-memory-validation.md)，已核对其 asammdf 实现和构建脚本与本次合并源码一致。两种实际冻结读取进程均通过 W04 800 项、yaundi 144 项逐值对照。
- 两个验证包均复用已安装依赖。全新 Windows 安装和 Modular 实包验收仍待完成。

## 1. 一句话结论

现在的补丁里**真正改了行为的只有一个十几行的纯 Python 函数**（`ChannelArrayBlock._factors`），却为它维护了一整条「下载源码 → 打补丁 → 各平台 C 编译（Windows 要 MSVC）→ 哈希锁 → 强制重装 → 分发修改版源码」的链路。改成**装官方 wheel + TraceLab 在打开数组前做一次行为探针、必要时就地替换这两个步长方法**，就能拿掉整条编译链。升级 asammdf 也会变成「跑审核脚本 → 改版本号 → 跑两份测试」。上游修好之后，探针会自动判定「无需修正」，补丁跟着自然退役。

## 2. 为什么现在做

### 2.1 现状每次升级的成本

`asammdf==8.8.32+tracelab.1` 是一个本地版本号，PyPI 上不存在。每次想换 asammdf 版本，都要走下面这些步骤：

1. 改 `source.lock.json`：新 sdist 的 URL、sha256，以及 4 个源文件哈希。
2. 重新 `git apply` 0001/0002，冲突时要手工重做补丁并更新补丁哈希。
3. 在**每个平台**上用 `build_wheel.py` 编译 C 扩展。Windows 依赖 MSVC 和 Windows SDK 探测，见 lesson `windows-reader-wheel-validates-target-compiler.md`。
4. 用 `install_wheel.py --install` 强制重装。这一步省不掉，因为版本号不变时 pip 会直接报 already satisfied。
5. 改三份 Windows 构建脚本和 `tests/test_import_packaging.py` 里的字面版本号与源码归档名。
6. 分发时附带**修改版源码归档**（LGPL 对修改版库的要求）。

### 2.2 2026-12-04 当晚的两起事故都出在这条链上

- **Windows Lite 构建反复失败**：8.5.0 的三轮 Lite 构建都停在 `build_wheel.py` 下载 asammdf sdist 这一步（TLS 中断，或约 5 分钟后被停止），根本没进入 PyInstaller。证据在 `.state/build-evidence/lite/20261204-22*`。
- **Mac 开发机突然打不开 MF4**：22:25–22:33 整个 `.venv` 被批量升级，PyPI 原版 8.8.35 覆盖了补丁版。之后所有含数组通道的 MF4 都报 `MDF arrays require the verified asammdf 8.8.32+tracelab.1 wheel`（`~/Library/Logs/TraceLab/tracelab.log` 22:36 起）。同一次升级还突破了 `nptdms==1.11.0` 和 `pya2ldb==1.0.332` 两个钉版，并让 `wrapt 2.5.2` 与 `python-can 4.6.1` 冲突（`pip check` 报错）。

### 2.3 上游现状（2026-12-04 实测）

| 文件 | 官方 8.8.35 与审过的 8.8.32 源码对比 |
|---|---|
| `blocks/cutils.c`（C 越界修复所在） | **sha256 完全一致** `c8a17dcc…806f`，与 `source.lock.json` 锁定值相同 |
| `blocks/mdf_v4.py`（数组展开调用方） | **sha256 完全一致** `c74ee368…455b` |
| `blocks/v4_blocks.py` | 只差两处：① 我们的 0001 步长修复（上游仍是错的）；② Py3.14/Windows 的 zstd 导入分支，与数组无关 |
| GitHub master 的 `_factors` | 仍是错误实现 |
| PyPI 8.8.35 发布物 | 有 `cp310-abi3` 的 win_amd64 / macOS arm64 / macOS x86_64 / manylinux wheel |

结论：**C 修复已经在官方发布物里**，0002 补丁只是身份标记。唯一缺的就是 0001 那段 Python。

### 2.4 这个 bug 对用户文件确实有影响

错误实现只在**行优先布局、维数 ≥2、且首尾两维长度不同**时才算错。1 维数组和列优先布局的结果恰好正确。testdoc 实测（全部为行优先）：

| 文件 | 数组形状 | 原版是否读错 |
|---|---|---|
| `mf4/2.W04_…mf4`、`mf4/5.W04_…mf4` | 8 个 1 维、1 个 `(800, 1)` | **会**：正确步长 `[b, b]`，原版给出 `[800b, b]` |
| `yaundi.MF4` | 约 280 个 1 维、2 个 `(8, 9)` | **会**：正确步长 `[9b, b]`，原版给出 `[8b, b]` |
| `scu3/*.MF4` | 无数组 | 不受影响 |

所以修正不能删，只能换一种更便宜的交付方式。

## 3. 方案比较

| | A. 维持自编译 wheel（现状） | **B. 官方 wheel + 运行时修正（推荐）** | C. 只等上游 |
|---|---|---|---|
| 升级成本 | 每版重新打补丁、各平台编译 | 跑审核脚本、改钉版、跑测试 | 不可控 |
| 构建依赖 | MSVC、联网下载 sdist | 只需普通 `pip install` | — |
| 分发义务 | 附修改版源码归档 | 分发的是未修改的官方 wheel | — |
| 数值正确性 | 正确 | 正确（探针保证，逐通道比对兜底） | 期间读错或拒读 |
| 上游修好后 | 还要再走一遍升级链 | 探针自动判定无需修正，择期删除 | — |

B 安全的理由：

- 修正点 `get_byte_offset_factors` / `get_bit_pos_inval_factors` 是纯 Python。唯一调用方是 `mdf_v4.py` 在 `add_array_components=True` 时展开数组。`mdf_reader.open_mdf` 和 `open_native_mdf` 都是先用 `add_array_components=False` 打开做校验，再重开展开。修正只要装在**第一次展开之前**就完全生效，而 `_array_extent` 里的门槛调用点恰好就在这个位置（`mdf_reader.py:82`）。
- `mdf_reader._array_extent` 自己会算一遍正确步长，再与 asammdf 的结果比对，对不上就抛 `MdfSafetyError`（`mdf_reader.py:83`）。修正万一没装上，错的数组也只会被拒，不会被静默读错。这条比对保持不动，作为第二道防线。
- 导入跑在子进程里（`import_worker`），即使 C 层出问题也只会让 worker 退出，不会拖垮 GUI。

## 4. 设计

### 4.1 新模块 `mf4_analyzer/io/asammdf_compat.py`

- 对外只暴露 `ensure_array_factors() -> ArrayFactorStatus`，有三种结果：
  - `upstream_ok`：原版已经正确，不打补丁。
  - `corrected`：已替换步长方法，并复测通过。
  - `unavailable`：接口变了，无法安全替换。
- 流程：先构造合成探针块，覆盖 `(2,3)` 行优先、`(800,1)` 行优先、`(8,9)` 行优先、`(2,3,4)` 行优先，以及 `(2,3)` 列优先。按 0001 的算法算出期望值，与 `ChannelArrayBlock.get_byte_offset_factors()` 和 `get_bit_pos_inval_factors()` 比对。
  - 全部一致 → `upstream_ok`。
  - 不一致 → 在类上替换这两个**公开方法**（不碰私有的 `_factors`，降低上游重构的影响）为 0001 算法 → 复测。复测通过记为 `corrected`，否则恢复原方法并记为 `unavailable`。
- 探针块怎么构造（用 kwargs 构造 `ChannelArrayBlock`，还是用最小桩对象调用未绑定方法），由 T1 先实测哪种在 8.8.32 和 8.8.35 上都可行。
- 幂等、加锁、结果缓存。**模块顶层不 import asammdf**，只在函数体内惰性导入，以守住 `tests/test_startup_import_boundary.py`。
- 0001 的算法与 LGPL 署名注释一起搬进这个模块。来源写明是 upstream issue #1318 / commit e79453d 的 Python hunk 回移。

### 4.2 `mdf_reader.py` 的门槛

- `_require_fixed_arrays()` 改为 `_require_array_factors()`：调用 `ensure_array_factors()`。
  - 结果是 `upstream_ok` 或 `corrected` → 放行。
  - 结果是 `unavailable` → 不抛 `ImportError`，交给现有的逐通道比对裁决：步长算对的数组（全部 1 维和列优先数组）照常导入，算错的数组按 `MdfSafetyError` 拒绝，并把原因写进导入诊断（「asammdf X 的数组步长接口已变化，需 TraceLab 复核」）。这样一来，**不会再出现「装错版本，整个文件都打不开」的情况**。
- `runtime_identity()` 删掉 `native_safety_revision`，改为记录 `array_factor_fix`（取上面三种结果之一）和 `asammdf_reviewed`（见 4.3）。父进程和 worker 仍按这份信息做一致性比对。
- `mdf_reader.py` 和 `asammdf_compat.py` 的文件头 docstring 要同步说明新机制。

### 4.3 「已审核版本」清单 + 一条命令的升级流程

- 新增 `mf4_analyzer/io/asammdf_reviewed.json`，为每个已审核版本记录 `cutils.c` / `mdf_v4.py` / `v4_blocks.py` 的 sha256、探针结论和审核日期。首条是 `8.8.35`。
- 新增 `tools/review_asammdf_release.py --version X`，做以下几件事：
  1. 把候选 sdist 下载到 `.state/asammdf-review/X/`。
  2. 拿上面三个文件的哈希与清单中最近一条比对。**哈希没变**就自动判为可接受；**变了**就打印 diff，由人复核 C 层越界路径和数组展开代码。
  3. 用 `pip install --target` 把候选 wheel 装进隔离目录，在子进程里跑探针，确认结论是 `upstream_ok` 或 `corrected`。
  4. 通过后写入清单条目。
- 以后升级 asammdf 只需要：
  ```sh
  .venv/bin/python tools/review_asammdf_release.py --version 8.8.36
  # 把 requirements.txt 改成 asammdf==8.8.36
  .venv/bin/python -m pip install -r requirements.txt && .venv/bin/python -m pip check
  TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/test_mdf_reader_safety.py tests/test_mf4_loader.py tests/test_asammdf_compat.py -q
  ```
- 运行时遇到**未审核版本**怎么办，见第 7 节 D1。推荐的做法是：构建期和测试期严格拒绝，运行时只记诊断告警，数组仍由探针和逐通道比对把关。

### 4.4 构建脚本与依赖声明

- `requirements.txt`：`asammdf==8.8.35`（官方版）。同时把 `wrapt<2` 写进去，修掉 python-can 的冲突（详见 T0）。
- 三份 `tools/build_windows_folder*.ps1` 删掉以下内容：`$MdfWheelBuilder`、`$MdfWheelInstaller`、`$MdfWheelDir`、`$MdfSourceArchive`，wheel 构建、强制重装、evidence 比对、源码归档存在性检查，以及 `--find-links`。原来调用 `_require_fixed_arrays()` 的预检，改成调用 `asammdf_compat.preflight(strict=True)`，要求版本在清单内且探针结果不是 `unavailable`，并把结果写进 build evidence。`-SkipInstall` 模式也走同一个预检。
- 删除 `tools/dependency_patches/asammdf/` 下的 `build_wheel.py`、`install_wheel.py`、`build-requirements.lock`、`source.lock.json`、`0002-build-identity.patch`；`.gitattributes` 去掉对应行。`0001-array-strides.patch` 留作上游 PR 素材，README 缩成一段说明，交代算法已搬到哪里、何时可以删除（D3）。
- `README.md` 第 5 行的安装说明改成普通 `pip install -r requirements.txt`，再补一小节「如何更新依赖」：用 `-r requirements.txt` 加 `pip check`，**不要**批量 `pip install -U` 所有过期包。

## 5. Tasks

> 每个 Task 只跑自己的 owner 用例和边界护栏，不跑全量。`scripts/select_test_gate.py` 当前对这些路径会崩（见 §8），owner 列表按人工判断列出。

### T0 本机环境恢复（不改代码，可先做）
- `.venv` 恢复钉版：`nptdms==1.11.0`、`pya2ldb==1.0.332`，并装 `wrapt<2`，然后跑 `pip check`。
- asammdf 先保持 8.8.35。T1+T2 落地前，Mac 上含多维数组的 MF4 仍会被拒；急用的话可以临时用旧流程重编 8.8.32 补丁版。
- pytest 已从 9.1.1 升到 9.2.0：跑 `tests/test_conftest_autouse_scope.py`，确认根 conftest 的 workaround 依然成立。
- 验证：`pip check` 无冲突，上述 conftest 用例通过。

### T1 `asammdf_compat` 模块与探针
- 按 4.1 实现。先确认探针块的构造方式在 8.8.32 和 8.8.35 上都可行。
- 新增 `tests/test_asammdf_compat.py`，覆盖：
  - 5 种形状/布局的步长期望值；
  - 模拟上游已修好时返回 `upstream_ok` 且不替换方法；
  - 方法缺失或签名变化时返回 `unavailable`，且原方法被恢复；
  - 幂等与并发调用；
  - 模块导入不拉入 asammdf。
- Owner：`tests/test_asammdf_compat.py`。护栏：`tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`。

### T2 `mdf_reader` 门槛替换与真实文件 oracle
- 按 4.2 实现。`tests/test_mdf_reader_safety.py` 要改两处：
  - `test_mixed_or_unverified_runtime_never_expands_arrays` 改写为「`unavailable` 时步长错的数组被拒、1 维数组照常导入」；
  - C 读取器的子进程用例去掉 `TRACELAB_MDF_SAFETY` 断言，改为在审核清单命中时才执行（仍在子进程里）。
- 真实文件 oracle：对 `2.W04_…mf4` 的 `(800,1)` 数组和 `yaundi.MF4` 的 `(8,9)` 数组，用原始记录字节独立解码，与 broker 导入结果逐元素比对。11-17 计划 T1 做过同类 oracle；若当时的脚本没有入库，就在 `scripts/` 补一个入库版本。testdoc 不入库，所以这一步是本机验收，不进常驻测试。
- Owner：`tests/test_mdf_reader_safety.py`、`tests/test_mf4_loader.py`、`tests/test_asammdf_compat.py`。护栏：`tests/test_startup_import_boundary.py`。
- 真机：Mac 上用 GUI 打开上述两个文件，确认不再弹依赖错误，数组通道数值与 oracle 一致。

### T3 审核清单、审核脚本、依赖声明
- 按 4.3 和 4.4 中涉及 requirements/README 的部分实现。
- 新增 `tests/test_asammdf_review_tool.py`：哈希未变自动通过、哈希变化输出 diff 且拒绝写入清单。全部用本地假 sdist，不联网。
- Owner：新测试 + `tests/test_asammdf_compat.py`（清单读取部分）。

### T4 Windows 构建脚本瘦身
- 按 4.4 改三份 ps1，并重写 `tests/test_import_packaging.py` 里与 wheel 相关的 7 个用例：保留 worker 和 transport 被收集的断言；预检顺序改成断言 `preflight(strict=True)`，`-SkipInstall` 也要覆盖；删除 vswhere 和补丁锁相关用例。
- `tests/test_windows_build_script.py` 当前没有钉 asammdf 字样，只需跑一遍确认。
- `tests/test_packaging_imports.py`：确认新模块会被 PyInstaller 收集。它在函数体内被导入，modulegraph 能扫到；必要时补进 hidden import 列表。
- Owner：`tests/test_import_packaging.py`、`tests/test_windows_build_script.py`、`tests/test_packaging_imports.py`。
- **真机验收**：在 Windows 11 虚拟机上完整跑一次 Lite 构建（不加 `-SkipInstall`），确认不再下载 sdist、不再探测 MSVC，并且产出的 EXE 能打开 W04 和 yaundi 的数组通道。Full 和 Modular 至少各跑一次预检。

### T5 文档与护栏同步（纯文档，不跑运行时测试）
- `CLAUDE.md` 的「`asammdf` 用打了补丁的 wheel，别随手升级/换源」改为：官方 wheel + `asammdf_compat` 运行时修正，升级走 `review_asammdf_release.py`。
- `AGENTS.md` 中的对应描述由 Codex 侧同步；动手前和你确认由谁改。
- `docs/analyzer/README.md` 的 Current Product Baseline 如果提到补丁 wheel，一并更新。
- 写一条 lessons-learned（`owners: [codex, claude]`），在 `INDEX.md` 登记：「第三方补丁只改纯 Python 时用带行为探针的运行时修正，不要自编译整包；钉本地版本号的包会被批量升级静默覆盖」。checks 给 `grep -n "tracelab.1" requirements.txt` 应无结果，以及 `pytest tests/test_asammdf_compat.py`。

### T6 往上游提修复（可选，对外操作，需你明确同意）
- 用 0001 的 hunk 加最小复现（行优先 `(2,3)`）给 asammdf 提 PR，并引用 #1318。
- 上游发版后：跑审核脚本，探针结果应为 `upstream_ok`。连续一个版本保持 `upstream_ok` 后，另开小 PR 删除替换逻辑，只保留探针与清单。

## 6. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 修正装在展开之后，导致失效 | 修正唯一入口就在 `_array_extent` 中、第二次 `factory(..., add_array_components=True)` 之前；T2 用 spy 断言调用顺序 |
| 上游改名或重构步长方法 | 探针按行为判定，失败回到 `unavailable`；逐通道比对拒绝算错的数组，不会静默读错 |
| 官方 Windows wheel 的 C 二进制与 `.c` 不符 | 审核清单只锁源码；T4 在 Windows 虚拟机上跑 C 读取器子进程用例和真实文件 oracle 作为二进制层验收 |
| 批处理或其他进程绕过 `mdf_reader` 直接打开 MDF | 现有调用点：`loader.py`、`source_adapters.py` 都经 `mdf_reader`；`acquisition_capture/writer.py` 只写不读数组。T2 加一条 AST 护栏：`mdf_reader` 和 `loader.ensure_mdf` 之外不许 `asammdf.MDF(` 读文件 |
| 回滚 | 旧流程的文件都在 git 历史里；`.state/dependency-wheels/windows/` 下的补丁版 wheel 和源码归档也还在，可以直接恢复 T4 之前的脚本 |

## 7. 待拍板

- **D1 运行时遇到未审核的 asammdf 版本**：推荐「放行 + 导入诊断告警」，数组正确性已由探针和逐通道比对保证。另一个选项是「拒绝含数组的文件」，更保守，但会重现今晚那种「装错版本就打不开」的体验。
- **D2 是否做 T6**（对外提 PR）。
- **D3 `tools/dependency_patches/asammdf/` 目录**：推荐只留 `0001-array-strides.patch` 和一段 README，其余删除；也可以整个目录移出。

## 8. 范围外，但本次规划中发现的问题

- **时域叠加模式 + 原生 MF4 崩溃**（`ui/plot_risk.py:144`/`:165` 读 legacy-only 的 `data`/`time_array`）：Mac 和 Windows 日志共 17 次 CRITICAL。另起修复，不并入本计划。
- **`scripts/select_test_gate.py` 遇到宽目录 fallback 时崩溃**：`:635` 往 `unmapped` 追加的条目缺 `kind`/`action` 字段，`:855` 打印时报 `KeyError: 'kind'`（例如 `--files mf4_analyzer/io/mdf_reader.py`）。`--json-out` 也写不出来。需要单独修，修完把 `mdf_reader` 和构建脚本的 owner 补进 `test_gate_routes.json`。
- **`io/loader.py` 的 `format_skipped_channels_notice` / `format_dropped_channels_notice` 无上限拼接通道名**：疑似导致 Windows 上 toast 宽度 2,286,160 px（日志 22:33:38）。
- **`import_process._read_json` 只处理 `FileNotFoundError`**：Windows 上读取正好撞上 `ready.json` 的替换时会报 `PermissionError`，导致 MF4 预热失败（不致命）。
