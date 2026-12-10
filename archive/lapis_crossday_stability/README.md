# Lapis 首次跨日稳定性与 FSRS-6 对照归档（2026-11-16）

本目录归档 2026-11-16 针对个人 Anki `Lapis` 词句挖掘卡所做的一次专题离线研究脚本。这些脚本不参与主流程的日报／年报／趋势图生成，而是读取保存在本地 `output/`（已被 `.gitignore` 忽略）中的冻结快照数据。

## 脚本说明

- `analyze_lapis_crossday_stability.py`：拟合首评 1–3 卡的首次跨日遗忘曲线，以按首学日期聚类 bootstrap 估计各组边际稳定性 $S$，并做衰减指数敏感性检验。
- `analyze_lapis_stability_by_rules.py`：按假名类型、单汉字注音长度、汉字普通话读音相似度四分位等日语规则分组估计首次跨日边际稳定性与 20% 留出日表现。
- `evaluate_lapis_rule_prediction.py`：按时间顺序执行 3 折双月前向验证（3,632 张测试卡），对比「仅首日评分」「评分 + 规则」「评分 + 首日耗时与日期」「评分 + 首日耗时与日期 + 规则」的 Log Loss、AUC 与 Brier。
- `compare_lapis_fsrs6.py`：使用 `fsrs-rs-python` 在同一时间外测试集上前向回放／训练官方 FSRS-6，并与首日评分模型及 FSRS-6 + 规则校准做对照。

## 依赖与复算

需要本地 `.venv` 中安装的 `numpy`、`pandas`、`scipy`、`patsy` 与 `fsrs-rs-python`，以及对应的私有快照输入文件（位于仓库根目录下 `output/lapis_*.csv|json`）。

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python \
  archive/lapis_crossday_stability/analyze_lapis_crossday_stability.py

OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python \
  archive/lapis_crossday_stability/analyze_lapis_stability_by_rules.py

OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python \
  archive/lapis_crossday_stability/evaluate_lapis_rule_prediction.py --ratings-only

OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=4 .venv/bin/python \
  archive/lapis_crossday_stability/compare_lapis_fsrs6.py
```
