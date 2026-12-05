# asammdf 数组步长修正

TraceLab 使用官方 asammdf wheel。`0001-array-strides.patch` 保留 [asammdf #1318](https://github.com/danielhrisca/asammdf/issues/1318) 的修正供上游提交参考，运行时实现和行为探针位于 [asammdf_compat.py](../../../mf4_analyzer/io/asammdf_compat.py)。该段算法源于 Daniel Hrisca 和 asammdf 贡献者的 LGPL-3.0-or-later 代码，见 [上游提交 e79453d](https://github.com/danielhrisca/asammdf/commit/e79453d6650c9f5d716447bdeac363fe3bb9e9a0)。钉版进入已审核清单且连续一版探针报告 `upstream_ok` 后，可在清理替换逻辑时删除此补丁。
