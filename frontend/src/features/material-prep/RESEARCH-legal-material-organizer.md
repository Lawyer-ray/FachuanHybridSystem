# 借鉴研究：`legal-material-organizer` 对「材料预处理」的意义

> **上游**：`github.com/cat-xierluo/legal-skills` → `skills/legal-material-organizer` v0.17.1
> （CC-BY-NC-4.0；本仓库 MIT。**只借鉴契约与数据结构设计，不复制代码**）
> **下游**：`frontend/src/features/material-prep`（阅读器 / 自动识别 / 归案）、
> `backend/apps/{pdf_splitting,message_hub,document_parsing}`
> **调研方式**：读全 `SKILL.md`（317 行）+ 7 份 references（1067 行）+ 5 个脚本里所有 `raise` 校验路径；
> 逐项对照本仓库现行实现与代码注释里记录的线上事故。
> **一句话结论**：它的**数据契约与闭环约束**值得借，它的**交付形态（Markdown 落盘 + 文件系统移动）不要借**。
> 我们有一半做得比它深；缺的是另一半——**台账与闭环**。

---

## 一、它到底是什么

一个给 Claude/Codex 用的 Skill：把律师收到的任何材料包（单文件 / 目录 / 压缩包 / 聊天导出 / 图片 / 音视频）
变成「可阅读、可追溯、可移交」的标准化材料包，**但不做案情分析和法律意见**。

它的分量不在 SKILL.md 的散文里，在四样东西上：

### 1. 五个数据容器（`materials_manifest.json`）

| 容器 | 解决什么 |
|---|---|
| `materials` | 单份材料入库记录，`material_id`（`M-000001`）稳定主键 |
| `material_sets` | 需要**共同读取**的一组材料（聊天组、文档组、待复核组） |
| `variants` | 同一材料的不同**可读形态**：原件 / OCR md / ASR 转写 / 视觉摘要 / 清洗稿，各带 `file_hash`、`generator`、`parent_variant_id` |
| `processing_runs` | 每次处理的过程记录：`run_type`、`status`、`producer`、输入输出变体、起止时间、失败原因 |
| `follow_up_candidates` | 后续候选动作：补材料 / 重 OCR / 人工复核 / 交给下游分析 |

关键字段：`primary_readable_variant_id`（**当前权威可读文本是哪一份**）、`readability_status`（六值受控）、
`processing_need`（待处理动作）、`source_chain` + `parent_material_id`（来源链）、`needs_human_review` + `review_reasons`。

### 2. 四条硬约束（代码里有对应校验，不是口号）

- **STORAGE-SEPARATION**：源目录放交付物；`archive/` 只放结构化元数据 + Markdown 投影；解压产物进 `work/`（每次扫描前重建）。
  元数据里**禁止**出现正文、OCR 全文、媒体文件。
- **TRACEABILITY-INTEGRITY**：展示编号、变体、材料组、父子来源、后续候选**都只能引用存在的材料记录**。
- **PROCESSING-CLOSURE**：「`completed` 必须同时关联材料 + 预处理候选 + 处理运行 + 主可读变体；
  不得仅修改状态字段来冒充处理完成」。落到脚本上是 `material_processing_handoff.py` 里一串 `raise`：
  非 `completed` **不得**登记 `output_path`/`variant_kind`；`output_path` 必须是 `work_dir` 内的**普通文件**、非符号链接、真实存在。
- **UNCERTAINTY-ROUTING**：可读性未知 / 部分可读 → 必须生成后续候选或人工复核标记，不许沉默。

### 3. 工具中立的交接合同

`export`（导出待处理任务：只说「这份材料需要什么**能力**」）→ 任何工具去处理 → `record`（回写：
`capability` ∈ {ocr, asr, visual_understanding, text_extract, web_capture, clean_markdown}）。
**不绑定任何模型/服务/脚本路径**。`extra_json` 上限 8KB 且禁正文键。

### 4. 验收是可执行的

`check_material_manifest.py --verify-files` 按清单登记的路径 **重算 SHA-256** 核对磁盘：
产物被改动、删除、换成符号链接 → 验收失败；不带该参数只验内部结构，回执诚实标 `files-unverified`。

---

## 二、我们已经在它前面的部分（不要再抄回去）

| 维度 | 它 | 我们 | 结论 |
|---|---|---|---|
| 取字与版面 | 明示「不检测 PDF 文字层，不内置 OCR/ASR/网页读取」，全交给外部能力 | 逐页三级选路（文本层 → 页缓存 → 云端整本 → 本地 OCR）+ 抽样判 `material_kind` + `layout_mode` 开关 + 缓存档位隔离（`_text_v2`/`_layout_v2`） | **我们更深** |
| 识别质量 | 只有 `readability_status` 六值 | 图形页 / 稀疏页 / 空白页 / **取字失败页** / 证件缺字段（`doc_missing`）/ 退化页 / 表格列数突变 / 跨页文字不一致 | **我们更深** |
| 坐标对照 | 无 | bbox 三家归一化 0–1 + `approx` 虚线区分"近似整页框" | **我们更深** |
| 多引擎 | 无此概念 | 双引擎分歧清单 + 自动裁定 + 四道闸门 + `JudgeGateReason`（开了没生效必须说清原因） | **我们更深** |
| 人工保护 | 「未确认不动手」的流程纪律 | `manualEdit` 痕迹 + 重跑前冲突询问（且在**提交云端任务之前**问）+ 恢复初始分段 | **平手，各有侧重** |
| 不确定性的诚实表达 | `readability_status = unknown` | `pagesUnknown`（页数是猜的，下游覆盖判断必须走保守分支）、`mdDrift`（两视图不同步必须看得见）、`NOT_VERIFIED` 同款措辞 | **我们更细** |
| 压缩包安全 | 10000 条 / 2GB / 路径穿越 / 符号链接 / 设备文件 | 1000 条 / 8GB / 压缩比 >100 判炸弹 / 流式增量计数不信 infolist / 嵌套不递归 / 加密与分卷预检拒绝 | **同级**（不必抄） |
| 增量与缓存 | `material_key = sha256:` 做增量匹配 | SHA-256 × 档位 × 页号页缓存 + 指纹回扫 | **同级** |

> 结论：**凡是"怎么把字读出来"的部分，我们已经领先，不要往回退。**

---

## 三、值得借的十条

### B1 · 变体登记与「主可读正文」 〔P1〕

- **它的做法**：一份材料可同时存在原件 / OCR md / 清洗稿 / 视觉摘要；`primary_readable_variant_id` 指向当前权威文本，其余保留可回溯。衍生内容**不混进主记录**，走 `variants` + `processing_runs`。
- **我们的缺口**：正文只有**一个槽位** `Segment.md`；重跑自动识别时 `keep` 分支只把人工正文搬回新分段（`auto-split-apply.ts` 的 `applyAutoSplitPreservingEdits`），**上一版机器正文直接消失**；`manualEdit.md` 只记一个 boolean。双引擎分歧管的是**框**，不是正文。
- **落点**：`Segment.mdSource`（最小版：`{kind: 'text_layer'|'cloud'|'local_ocr'|'manual', engine?, jobId?, segPk?, at, mdHash}`）+ 可选 `mdPrev`（上一版正文，限 1 版）。段头显示「这段字哪条路读出来的」——`segment-backend-note.ts` 已经在做同类的**来源归因**（哪几段是规则引擎兜的），扩展口径一致。
- **判据**：任一段能回答「这次正文是谁产出的、上一版是什么」；重跑不再丢版本。

### B2 · 处理运行台账（`processing_runs`） 〔P1〕

- **它的做法**：每次处理一条记录（类型 / 状态 / 生产者 / 输入输出变体 / 起止时间 / 失败原因），且**回写必须挂 `candidate_id`**——处理不能凭空发生。
- **我们的缺口**：`PdfSplitJob` 在后端有，但草稿里只剩**结果**；进度与 summary 是会话态。律师第二天打开包，看不到"上次跑的是哪一次、用了几个引擎、失败过没有"。`judgeState` 落草稿的理由（"律师真正会问的时机是明天再打开这个包"）**完全适用于 run 历史**，但我们只落了 judge 那一项。
- **落点**：`DraftState.runs?: RunRecord[]`（`{id, kind: 'auto_split'|'ocr'|'office'|'photo', engines[], targets: mi[], status, startedAt, finishedAt, error?, costHint?}`，上限 20 条滚动）。与 `judgeState` 同级持久化。
- **判据**：「这包为什么没有坐标 / 为什么这批是规则引擎兜的 / 上次哪位失败」全部能从台账回答。

### B3 · 完成判定的闭环（PROCESSING-CLOSURE）——落成代码，不是注释 〔P0〕

- **它的做法**：`completed` 必须关联材料 + 候选 + 运行 + 主可读变体四件套；产物必须在 `work_dir` 内、非符号链接、真实存在；验收时**重算 SHA-256**。
- **我们的缺口**：`quality-types.ts` 里 `ocr_failed_pages` 的注释记录着 2026-11-25 的真实事故——某页整案核心事实（标的金额 + 生效刑事判决编号）**静默消失**，任务却是成功的。`mdDrift` 是同一条原则，但只覆盖"块 vs 正文"这一对；**没有任何一处校验"段标了已识别、正文却为空/少页"**。归案时的页数只用过一次，且是"是否覆盖整份 → 可省切页往返"的**优化**，不是门禁。
- **落点**：
  1. 段级「已识别」判定 = `md` 非空 ∧ 页覆盖集合 == `refs` 集合 ∧ 无 `ocr_failed_pages` 命中（纯函数，进 `draft/`）；
  2. 归案前**覆盖对账**：每个源 `mats[mi].pages` vs 各段 `refs` 并集，缺页 / 重页 / 页数未知 → 阻断或显式确认（`pagesUnknown` 已有保守分支先例）；
  3. 失败一律带 reason code（`JudgeGateReason` 是现成范式）。
- **判据**：任何"标了成功但内容缺一块"的情形，在 UI 上一定看得见；归案前不可能带着缺口悄悄过去。

### B4 · 不确定路由 → 一张「这包还剩哪几件事」的台账 〔P0〕

- **它的做法**：`follow_up_candidates` 四种类型（预处理 / 人工复核 / 补材料 / 交给下游），带优先级与状态机（`candidate → completed` 必须闭环，`failed` 必须保留复核候选）。
- **我们的缺口**：`DocTodoDrawer`（证件页待补录）是**单类**清单，写得很好（按缺字段数排序、`缺：—（建议整页核对）` 不装作没问题），但同类信号散在各处：图形页、取字失败页、跨页不一致、`layout_unavailable_reason`、未识别素材、分歧待核对。
- **落点**：`draft/todos.ts` **纯函数派生层**（不吃 I/O），输入 = `pageQualityByMi` + `inconsistencies` + `engineDisagreements` + `mats` 未识别状态，输出统一 `{code, 严重度, 定位(源+页), 一键跳转, 可标记已处理}`；"已处理"复用 `engineChecked` 的键式持久化。`DocTodoDrawer` 成为它的一个筛选视图。
- **判据**：打开任一材料包，10 秒内能列出"还有几件事、分别翻哪一页"，且每条可跳。

### B5 · 身份与展示分离（`material_id` vs `display_code`） 〔P2〕

- **它的做法**：稳定主键永不进律师视野；展示编号可随理解调整，且**改展示编号不改身份**；旧编号进 `legacy_ids`。
- **我们的缺口**：`Segment.id`（本地稳定）vs `fn`/`fnAuto`（可改，改过就不再跟随）已经分离得不错；`splitRef`（`jobId` + `pk`）必须贴身带、丢了就只能靠页范围猜——这条注释写得比上游还警醒。**没做**的是：归案后的文件名即展示名，没有"编号"这一层；`DraftState` 也没有 `schemaVersion`。
- **落点**：若将来做归案后的目录/文件命名（前置动作是 `DRAFT_SCHEMA` 与前缀规则），照上游"身份 / 展示 / 旧值"三分。
- **判据**：重命名不改变任何后端引用；编号重复可以被机器检出。

### B6 · 三层存储分离 → 草稿别当仓库存正文 〔P2〕

- **它的做法**：交付物 / 元数据 / 工作副本三处分离，工作副本**可重建**且每次扫描前清空；元数据里禁正文。
- **我们的缺口**：`draft_state` 存 `Segment.md` + `positioned blocks`（坐标可能上千块）+ 质量统计，单条 JSON 可以很大；而 1GB 附件曾直接把标签页内存吃满（`fetchAttachmentBytes` 整份 ArrayBuffer 驻留，现已加预算）。
- **落点**：给 `draft_state` 设**体积预算**：超限时先丢 `blocks`（保 `md`）、再丢 `details`，**并把丢掉的字段写进草稿**（`dropped: ['blocks']` + 原因）——照 `layout_unavailable_reason` 的诚实口径，不静默降级。进一步可把整本 md / 全量坐标改成按需拉。
- **判据**：164 页卷宗的草稿保存/加载不因体积拖垮；任何字段被丢弃都有显式记录。

### B7 · 字段治理：`schemaVersion` + 受控值 + `extra_json` 逃生舱 〔P0，最便宜〕

- **它的做法**：固定语义用结构化字段，不稳定内容进 `extra_json`（≤8KB、禁正文）；关键枚举全部受控（`readability_status` / `processing_need` / `variant_kind` / `run_type` / `status`）；未知值不崩、不误报。
- **我们的缺口**：material-prep 里 **34 个文件、81 行注释**在讲「旧草稿/旧任务没有这个键 → 缺省按 X 处理」。兜底本身写得极好（`Inconsistency.kind` 的字符串兜底 + 未知值回退 `frequency` 是范式），但**没有一个 `schemaVersion` 统一表述"这是第几版草稿"**，也没有一份受控值总表；新增一个识别能力就要在 N 处补同样的兜底。
- **落点**：`DraftState.schemaVersion: number` + 本文件附录式的一页受控值表 + 一条规范：「后端新增取值 → 前端按字符串兜底 + 未知值走保守分支 + 注释写清回退口径」。
- **判据**：新增识别能力时，兜底改动收敛到 1–2 处；"这草稿是哪一代"可从数据回答。

### B8 · 事前清单 + 按需处理（成本闸两条线） 〔P1〕

- **它的做法 A（干跑）**：chat-html 路径强制 `--chat-html-dry-run` 先出清单，律师确认域名与数量后才真下载，最后在清单末尾追加"外部资源抽取对账"小节。
- **它的做法 B（按需注解）**：`注解判断表`——证件证书 / 合同正文 / 判决书「OCR 原文已自解释，不注解」；只有截图、聊天、现场照片才追加中性注解。
- **我们的缺口 A**：`askRerunChoice` 已经在**提交云端任务之前**算冲突（位置正确），但没有一张"本次将花多少"的清单：几页、走哪条路、跳过哪些、开 `layout` 会多花多少。归案侧 `AssignModal` 也只有一句"将追加到所选案件"，没有"将写到哪个目录、哪些会重命名"。
- **我们的缺口 B**：对已经能直接读的正文再跑 LLM 摘要/命名的成本闸没有成文判据。
- **落点**：识别前一张「预计页数 × 引擎 × 跳过清单」；归案前一张「目标路径 + 重命名清单」。成本闸写成一张"什么材料不值得再花钱"的判据表（可放进 `backend/apps/pdf_splitting/DISPATCH.md`）。
- **判据**：所有会花钱 / 会移动文件的动作，都先看清单再执行。

### B9 · 拒绝也要留痕并可展示 〔P2〕

- **它的做法**：下载被拒、解压越界、OCR 失败，一律写入 `review_reasons` 与 `processing_runs.error_message`——**拒绝本身是事实，不是异常**。
- **我们的现状**：压缩包防线已经很强（穿越条目「直接丢弃并计数」）；但拒绝原因散在不同层的 toast 与日志里。
- **落点**：拒绝/跳过统一进 `reviewReasons` 同款结构，归并进 B4 的待办台账。
- **判据**："为什么这份材料没被处理"在 UI 里有答案，不用翻日志。

### B10 · 能力与供应商解耦 〔P2〕

- **它的做法**：任务只说"需要 ocr / asr / visual_understanding"，不说用哪个服务；新增能力不改调度。
- **我们的现状**：`CLOUD_ENGINES` 把**供应商**当选项给律师勾选（这是对的，律师要知道在为谁付费），但"能力"维度没有独立表达；`layout_unavailable_reason` 已是"能力不可用"的先例。
- **落点**：调度层按 capability（ocr / layout / asr / visual）分层，供应商是实现；前端仍按供应商展示与计费。
- **判据**：接第三家引擎不改选路逻辑，只加实现。

---

## 四、明确不借的五条

1. **`reference_level` A/B/C/D + `reference_score`（参照度评分）**
   它把"材料价值"量化并排序。本系统明确不做证据标签与证明力评价，一旦引入，`A001` 这种编号会被律师读成"这是第一档证据"。
   要排序只用**过程事实**（缺几个字段、是否缺页、是否待复核），不用价值判断。

2. **三份 Markdown 交付物（材料清单 / 材料说明 / 材料综合分析）**
   我们已有 UI + DB。再落一份 md 到磁盘，就是第二个事实源，必然漂移——这正是仓库反复强调的"禁止手抄一棵平行树"。

3. **「律师确认 → 批量移动 + 重命名 + 回写引用」的文件操作流程**
   我们的归案是交互式的、写入 DB 后由后端建目录。照抄会把可回滚的数据库事务换成不可回滚的文件操作。

4. **`archive/` / `work/` 的目录形状本身**
   那是单用户 CLI 在文件系统上的约束。只借"元数据与工作副本分离、工作副本可重建"这条**原则**。

5. **「不检测 PDF 文字层，把判断全交给能力方」的能力中立原教旨**
   我们的抽样判定是为了**控成本 + 拿坐标**（电子页零成本、扫描页上云）。退回"全交出去"等于放弃这两项收益。

---

## 五、优先级与改动面（估算）

| 序 | 项 | 主要落点 | 量级 | 为什么这个顺序 |
|---|---|---|---|---|
| P0-1 | **B7** `schemaVersion` + 受控值表 | `types.ts`、`draft/index.ts` | 0.5d | 最便宜，且后面每一项加字段都受益 |
| P0-2 | **B3** 完成判定闭环（段级已识别 + 归案覆盖对账） | `draft/` 纯函数 + `use-assign-launch.ts` | 1.5d | 唯一直接对应**已发生事故**的一项 |
| P0-3 | **B4** 待办台账（`DocTodoDrawer` 一般化） | `draft/todos.ts` + 右栏一个入口 | 2d | 把散落的 7 类信号收成一张律师能用的清单 |
| P1-1 | **B1** 正文来源 + 上一版 | `Segment.mdSource` + 段头 | 1.5d | 重跑不再丢东西；来源归因已有先例 |
| P1-2 | **B2** 运行台账 | `DraftState.runs` | 1d | 与 `judgeState` 同构，几乎照抄 |
| P1-3 | **B8** 事前清单（识别成本 / 归案路径） | 工具栏 + `AssignModal` | 1.5d | 花钱与移动文件前的最后一道闸 |
| P2 | **B5/B6/B9/B10** | — | 各 0.5–1.5d | 结构性改善，不紧急 |

**不建议一次性全做**：B3 + B4 是"律师可感知的正确性"，其余是"工程可维护性"。先做 P0。

---

## 六、需要主人拍板的三个取舍

1. **草稿瘦身（B6）**：正文与坐标留在 `draft_state`（离线可读、刷新即见），还是按需从后端拉（草稿小、多一次请求）？
   现状是"都留"，代价是大卷宗草稿可能很重。倾向：留 md、**超限才丢坐标并留痕**。
2. **归案命名要不要引入编号（B5）**：`A001 xxx.pdf` 这类前缀，是律师文件管理习惯，还是对律师来说是噪音？
   这直接决定要不要做 `display_code` 这一层。
3. **待办台账是否成为归案门禁（B3×B4）**：哪些 todo 未清零时**不许**归案（缺页？取字失败页？），哪些只是提示？
   这是产品判断，代码不该自己定。

---

## 七、顺带发现的两处文档失真（顺手可修）

`frontend/src/features/material-prep/components/reader/auto-split-targets.ts` 与
`use-auto-split.dom.test.tsx` 都写着「见 `docs/material-prep-dispatch.md`」，**该文件不存在**；
实际内容在 `backend/apps/pdf_splitting/DISPATCH.md`（那份文件开头正解释过"不放 docs/ 的原因"）。

这恰好是上游值得借的一个小地方：它的 SKILL.md 末尾有「参考文件路由」一节，
**每个引用都真实存在**，并由 `validate_release.py` 守着。

---

## 附：上游文件索引（按借鉴价值排序）

| 文件 | 借什么 |
|---|---|
| `references/field-dictionary.md` | B1/B2/B4/B7 的全部字段语义与受控值 |
| `scripts/material_processing_handoff.py` | B3 的校验清单（`raise` 逐条即规则） |
| `references/material-processing-checklist.md` | B4 的待办判据、B8 的按需注解表 |
| `references/organization-and-naming-rules.md` | B5 的身份/展示分离（参照度那节不借） |
| `references/material-source-matrix.md` | 材料类型 → 首步动作的分流表（对照我们已实现的选路） |
| `SKILL.md` | 四条硬约束、阻断条件清单 |
| `references/chat-html-extract.md` | B8 的干跑—确认—下载—对账四步 |
