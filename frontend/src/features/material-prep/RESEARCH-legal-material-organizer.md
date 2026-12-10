# 借鉴研究：`legal-material-organizer` → 材料预处理（第二轮 · 实证版）

> **上游**：`github.com/cat-xierluo/legal-skills` → `skills/legal-material-organizer` v0.17.1（CC-BY-NC-4.0；本仓库 MIT，只借契约与结构设计，不复制代码）
> **方法**：上一版是**读它的文档**得出的结论，多处被实测推翻。本轮用 4 条并行车道重做：
> ① 把 164 页真实卷宗 + 93 页证据册 + docx + jpg + 双层 zip 组成混合包，**真跑** `scan_materials.py` / `handoff export·record` / `check_manifest --verify-files`；
> ② 只读导出 `fachuan_dev` 全部非空草稿 + 旗舰 job 的 `analysis/*.json` 做 join 实测；
> ③ 逐条 steel-man 推演上游约束套在我们数据流上的后果；
> ④ **盲测**设计 12 道题（不看任何结论文档），再给两套模型打分。
> 证据文件：`/tmp/lmo-eval/{A-upstream,B-our-data,C-steelman,D-qset,E-verdict}.md`（脱敏，全部只读复现）。

---

## 0. 三句话结论

1. **上游的数据模型大部分是空壳**：`variants` 12/12 都是 `original`、`reference_level` 12/12 是字面量 `D`/`0`、`annotation_*` 全 null 且无写入方、`ocr_status`/`ocr_output_path` 是死字段（record 回写也不更新）、`readability_status` 只是**扩展名查表**（`.txt`=readable、PDF=unknown）。真正硬的是**契约与校验**：export 任务契约、record 的白名单 + `work_dir` 边界、check 的四道约束 + **真算 SHA-256**。
2. **它的 schema 里没有「页」**：164 页 68MB 扫描件与 93 页电子件得到完全相同的 `unknown → partial` + `need_ocr_or_visual`，页数/页号/坐标/人工编辑/消息流转五类事实一条都不表达 → 12 道评测题它只独立答得出**半道**（Q12 的来源链）。
3. **我们的问题不是缺字段，是"已经算出来的过程事实没落到律师看得见的那一层"**：
   `mdDrift` **0/112 段**、`manualEdit` **0/112 段**、`pagesUnknown` **0/11 mats**、`ocr_failed_pages` 非空 **0/9 份**、
   有坐标的页 **135/164**（缺的 29 页 **恰好等于**本地 OCR 取的 29 页）。
   → **要抄的不是它的字段骨架，是它的闭环纪律；要补的是我们自己算出来却没落盘的页级事实。**

---

## 1. 盲测评分矩阵（12 题 × 两套模型）

题集来自真实劳动与真实事故（`ocr_failed_pages` 的 2026-11-25 静默丢页、68MB 整卷、`mdDrift`、`layout_unavailable_reason`、证件缺字段…），
R=只靠识别快照可答，F=只靠流转可答，J=两边对账才答得出。

| 题 | 上游模型（实跑） | 我方模型（DB+产物实测） | 判定 |
|---|---|---|---|
| Q01 少了一页？ | 不能，无 `page` 字段 | 半：字段存在（`page_quality_summary.py`），但旗舰 164 页任务产的是旧 6 键，`ocr_failed_pages` 非空 **0/9** | 我方 |
| Q02 宗地图在哪页？ | 不能，无页无内容分类 | **能**：`graphic_pages` 6 页（41/98/100/101/**147/148**）、`sparse` 21 | 我方压倒 |
| Q03 这句在第几页哪个位置？ | 不能，无 rect | **能但有硬洞**：`positioned` 覆盖 135/164，缺的 29 页 == `source_method='ocr'` 的 29 页（集合相等=True） | 我方 |
| Q04 列表改对了正文还是旧的？ | 不能，无块概念 | 半：机制齐，实盘 **`mdDrift` 0/112** | 我方 |
| Q05 开了补版面还是点不出框？ | 不能 | 半：`layout_unavailable_reason` 后端产、`summary_contract.py` 明写「界面不展示」，前端 0 处消费 | 我方半场（有意） |
| Q06 身份证号没读出来翻哪页？ | 不能 | **能**：`doc_hints={23:id_card,30:marriage}`、`doc_missing` 2 条 | 我方 |
| Q07「缺：—（建议整页核对）」能跳过吗？ | 不能 | **能**，且语义是设计过的（`missing: []` ≠ 没问题） | 我方 |
| Q08 同一枚章两种写法？ | 不能 | 半：`inconsistencies` 只活在 `summary_payload`（8/11 有键、**1/11 非空**），草稿 **0/9** | 我方（允许读 summary 时） |
| Q09 两引擎打架怎么一条没裁？ | 不能 | 半：分歧 2/9 草稿、judge 总账 2/11 job；旗舰 332 条分歧**无 judge 键** | 我方 1/11 |
| Q10 昨天逐字改的 3 段还在吗？ | 不能，无编辑模型 | 半：机制齐，实盘 **`manualEdit` 0/112**（只有 legacy `manual:true`） | 我方 |
| Q11 归案后点开怎么是整卷？ | 不能，无页数 | 半：`pagesUnknown` 机制齐，实盘 **0/11** | 我方 |
| Q12 客户发了几次、哪个压缩包、重复了吗？ | **半**：`!/` 全链 + 12/12 sha256，但无消息概念、无去重（`grep dedup` 0 命中） | 能：`(source,message_id)` 唯一 + `received_at` + `expanded_from`，但嵌套不递归、转换跳过附件只 warning | 我方（上游在"哪一条"上更精细） |

**三个口径杠杆**（会影响评分，需拍板见 §7）：是否允许读 `summary_payload`（Q05/Q08/Q09 的及格线只靠它满足）、默认 `layout_mode` 代码与文档不一致、以及"无数据必须说无数据"这条判分口径。

---

## 2. 上游实测：哪些字段是真的，哪些是壳

| 真填 | 空壳 / 死字段 |
|---|---|
| `material_id`/`display_code`/`display_path`/`size_bytes`；`fingerprint` + `variants[].file_hash`（12/12 真 sha256）；`container_relations`（6 条，`outer.zip!/外层/inner.zip!/附件/合同.docx`）；`processing_runs(extract)`；`extra_json` | `variant_kind` 12/12 `original`；`reference_level/score/basis` 12/12 `D`/`0`/字面量；`annotation_*` 无写入方；`suggested_name`/`organized_path` null；`ocr_status`/`ocr_output_path` 死字段；`readability_status`/`processing_need` 是**扩展名查表**不是"读过了" |

**两个实测 bug（值得记，因为它们正好是我们要防的病）**

1. 默认 `work/` 落在隐藏目录 `.legal-material-organizer/` 下，`is_hidden()` 逐段判 `startswith('.')` → 解包产物被整批跳过：同一包 `材料数量 6`，加 `--include-hidden` 变 `12`，而 `parent_material_id` 全 null、`source_chain` 全空；此时 `check_material_manifest --verify-files` 仍报 `storage-violation-count: 0` —— **扫描器与校验器"一致的静默"**。
2. `references/material-processing-checklist.md` 承诺提取「页数」，schema 里根本没有页数字段。

> 教训直接可迁移：**"文档承诺 > 数据模型"是这类系统的通病；校验必须打回磁盘/产物，不能只验清单内部一致性。**

---

## 3. 我们的实测缺口（本轮新增的硬事实）

### 3.1 坐标洞：29 页没有 bbox，原因可判定

旗舰 164 页 job：`pages.json` 164 页 = `mineru_ocr` 135 + `ocr` 29；`segments_md.json` 的 `positioned` 覆盖 135 页。
**`set(无坐标页) == set(source_method=='ocr' 的页)`，集合相等为 True**（缺的页号：5,36,37,42,47,53,…147,…159）。
→ 本地 OCR 兜底路径不产框，且**草稿里没有任何字段说明"这页为什么没有坐标"**。45 段里 **10 段（22%）跨两种来源** → 来源必须记在**页**上，记在段上会对 22% 的段说假话。

### 3.2 链断了：job ↔ 包 ↔ 草稿对不上号

| 事实 | 实测 |
|---|---|
| `PdfSplitJob.pack_message_id` | **2/11** 非空，3 个 failed job 全 NULL |
| 草稿 `splitRef.jobId` | **2/9** 份草稿有（48/112 段），旗舰 579 **0 段**有 |
| 双向能对上 | **1 对**（688 ↔ `78d9b0cb`） |
| 最强证据 | 草稿 579 的 **45 段 md 与 job `f93635cb` 的 `segments_md.json` 逐字节相同（45/45）**，却对不上号 |

→ 律师问"这包是哪次跑的、上次为什么失败"，数据上**不可能回答**，只能翻服务器日志。

### 3.3 我上一版设计的对账口径是错的

`mats[].pages` vs `segs[].refs` 实测 **9/9 零缺口、0 越界** → 这道闸永远绿，实测 0 收益。
真洞在**坐标/正文层**：`refs` 164 页 / `blocks` 135 页 / `md` 键缺失 6 段。
（`pagesUnknown` 定义了但从未落盘：**0/11**。）

### 3.4 静默跳过（与上游 UNCERTAINTY-ROUTING 同病）

- `convert_to_material_pack`：逐附件 `logger.warning + continue`，只有全失败才抛（`inbox_convert_service.py:128-140`）；线上每天约 6 次"回传件归位失败已跳过"只留 WARNING。
- `bindSegments`：`if (!original) continue`、`catch {}` 后仍只回 `boundCount`（`api/cases.ts:376-400`）→ 10 段里 2 段失败仍是"已绑定 8 份"的绿 toast。
- `applyAutoSplit` 覆盖有洞时 `return d`，收尾 toast 仍按后端段数报"已分段 N 段"。

### 3.5 复用键弱：没有 hash

上传 meta 只存名字/大小/`part_index`，无 hash；`find_reusable_job` 按「同名 + 同页数 + 包」匹配，注释自认**不唯一**（`job_service.py:294-298`）。同一包内换一版同名同页数的 PDF → 旧 OCR 正文被当成新文件的识别结果写进段。

### 3.6 同一份正文两个事实源

`draft_state.segs[].md` 与 `jobs/<id>/analysis/segments_md.json` 内容相同（45/45 逐字节），但只有 job 侧知道它是怎么来的、花了多少钱。
体积不是问题：`pg_column_size` p50/p90 = **8B**、max **349KB**、>512KB **0 份** → 上一版"草稿太大要瘦身"的定性**错了**，真问题是**副本唯一性**。

### 3.7 段 id 是模块级计数器（活 bug，不是未来隐患）

`draft/seg-id.ts`：`let segSeq = 0` + `nextSegId()`，刷新页面归零，`ensureSegIds` 只在读路径补号。
→ 刷新后再切一段会再 mint 一个 `seg-1`，与草稿里已有 `seg-1` 撞车，`key={seg.id}`、`blockKeyOf`、`CaseMaterial.source_segment_ref` 一起错位。

---

## 4. 上一版勘误（读文档 vs 实测）

| # | 上一版说法 | 实测 | 修正 |
|---|---|---|---|
| E1 | 「识别质量我们更深」 | `pageQualityByMi` 2/9；旗舰是旧形状且无 `ocr_failed_pages`；非空 0/9 | **代码层成立、数据层不成立**：把"代码里有"当成了"数据里有" |
| E2 | 「坐标对照我们更深，无缺口」 | 29/164 页无坐标 = 21.7% 正文，原因 = 本地 OCR | 有**硬洞**，且可判定可修 |
| E3 | 「多引擎我们更深」 | judge 总账 2/11，旗舰 332 条分歧无 judge 键 | 成立但样本 1/11 |
| E4 | 「人工保护平手」 | 上游根本无编辑模型（`confirmation_status` 12/12 待处理） | 应为我方更强 |
| E5 | 「压缩包安全同级」 | 上游 10,000 条/2GB 且 `expanded_bytes=sum(member.file_size)` **信任 infolist 声明**；我们 1000 条/8GB + 流式实测字节 | 「不必抄」对，「同级」错；另发现本模块 docstring 写"200 条/200MB"与常量差 5×/40× |
| E6 | 「增量与缓存同级（sha256）」 | 上游 12/12 真算；我们上传无 hash、复用键不唯一 | **推翻**，我们弱一档且有明确失败路径 |
| E7 | B2 落点 `DraftState.runs[]` | 台账已在服务端（11 个 `PdfSplitJob`），缺的是链 | 改为**先补链**，不新建第三份副本 |
| E8 | B3 归案前"页覆盖对账" | 9/9 零缺口，永远绿 | 换成**坐标/正文覆盖**口径 |
| E9 | B6「草稿太大」P2 | max 349KB、>512KB 0 份 | 定性错，改判**副本唯一性** |
| E10 | B1 段级 `mdSource` | 45 段里 10 段跨源 | 粒度必须是**页** |
| E12 | B5 段 id「已经分离得不错」P2 | `segSeq` 模块级、刷新归零 | 升级为**活 bug** |
| E13 | B9 拒绝留痕 P2 | 逐附件 `warning+continue` | 升级：不是"散"，是**静默** |

判断正确、应予保留：四条硬约束真会响（A 实测五个场景 exit 3）、`--verify-files` 重算 SHA-256 是我们唯一没有对应物的能力、"三份 Markdown 交付物不借"（脚本只产一份清单，另两份要模型手写）、"文件操作流程/目录形状不借"、"能力中立原教旨不借"。

---

## 5. 最终可借清单（按实测收益排序）

> 入选门槛：有实测数字，或代码里存在明确的失败路径。**实测 0 收益的一律不列**。

### L1 · 页级取字来源 +「为什么没坐标」落进草稿
- **缺口**：页级 `source_method` 只在 `pages.json`（mineru_ocr 135 / ocr 29），草稿 0 处；缺坐标的 29 页 == ocr 的 29 页；45 段里 10 段跨源。
- **改动面**：`page_quality_summary.build_page_quality_summary` 增 `sources_by_page` / `no_bbox_reason`；`draft/page-quality.ts` 收窄 + 多源归一；落盘 `auto-split-apply.ts`；文案 `RailSegRow.tsx` / `SegmentMarkdown.tsx`。
- **不做会怎样**：「开了补版面为什么还是点不出框」永远只能答"再跑一次"；29 页在庭上指不了位置。
- **反例**：46 页以内纯电子件没有这个洞，别加第二行提示——噪声会让真正的告警被忽略。

### L2 · 对账口径改成「坐标 / 正文覆盖」
- **缺口**：页覆盖 9/9 零缺口（旧口径永远绿）；真洞 `refs 164 / blocks 135 / md 缺 6 段`。
- **改动面**：新增纯函数 `draft/coverage.ts`（`bboxCoverageOf` / `emptyMdSegs`），接进 `auto-split-apply.ts` 的收尾提示与 `use-assign-launch.ts` 归案前。
- **不做会怎样**：带着 29 页无坐标的稿归案，绿 toast 说"已分段 45 段"——与 2026-11-25 取字静默丢案同型。
- **反例**：无坐标**不能**做归案阻断（3 份老草稿 blocks 为 0，一阻断全锁死）；只阻断"md 为空的段"。

### L3 · 补 job ↔ 包 ↔ 草稿的链（先于任何台账）
- **缺口**：`pack_message_id` 2/11、`splitRef` 2/9、双向 1 对；579 与 `f93635cb` md 45/45 逐字节相同却对不上号。
- **改动面**：`job_service` 建任务时写 `pack_message_id`；`api/pdf-split.ts` 提交带 pack；`auto-split-apply.ts` 写 `splitRef`；读侧 `material_draft_md_service._load_seg_md` 同时认 `id`/`legacyIds`。
- **不做会怎样**：失败留痕在数据上不可能；"这包是哪次跑的、花了多少"只能翻日志。
- **反例**：只为"给律师看历史"拼 summary 也够；不要为此新建 `DraftState.runs[]`（第三份副本）。

### L4 · 跳过必留痕（UNCERTAINTY-ROUTING 的最小版）
- **缺口**：`convert_to_material_pack` 逐附件 `warning+continue`；`bindSegments` `continue`/`catch {}` 只回 `boundCount`。
- **改动面**：`convert_to_material_pack` 返回 `skipped[]` → 包级 `reviewReasons`；`api/cases.ts` 的 bind 回执带失败明细；`draft/review-items.ts` 加一类信号。
- **不做会怎样**：包静默少一份材料，律师以为齐了直接交；事后无法回答"为什么这份没进来"。
- **反例**：`__MACOSX`/`.DS_Store` 这类噪声跳过**不要**进待办，否则清单第一周就被无视。

### L5 · 上传即算 sha256，复用优先按 hash
- **缺口**：上传 meta 无 hash；`find_reusable_job` 注释自认"同名+同页数不唯一"。
- **改动面**：上传落盘流里流式 sha256 → `attachments_meta.sha256`；`PdfSplitJob.source_sha256`；`find_reusable_job` 优先比 hash，缺 hash 才退回旧键。
- **不做会怎样**：换一版同名同页数 PDF → 旧 OCR 正文被写进新文件的段；`CaseMaterial.source_file_hash` 只在 bind 算一次，验收也发现不了。
- **反例**：若附件在对象存储、列举能取 ETag/MD5，就别再读一遍算 sha256（68MB×N 的二次 IO 不值）。

### L6 · `DraftState.schemaVersion` + 迁移入口收敛（L1–L3 的前置）
- **缺口**：9/9 草稿无该键；12 个顶级键的兼容靠散落函数（`isEmptyDraft`/`ensureSegIds`/`adoptLegacyPageQuality`）。
- **改动面**：`types.ts:DraftState` + `draft/state.ts` 读取入口收敛到一处。
- **不做会怎样**：L1/L2 一加字段，迁移条件继续堆 `if ('x' in d)`，永远分不清"这草稿是哪一代"。
- **反例**：若 L1–L3 都不做，只加版本号是纯仪式。

### L7 · 候选状态机（只借「失败不得静默关闭」）
- **缺口**：`doc_missing` 没有"已处理/忽略"，补完字段后清单永远挂着；`engineChecked` 只覆盖引擎分歧。
- **改动面**：`draft/page-quality.ts` 清单 + 把 `engineChecked` 的键式持久化推广到 `doc_missing`/`ocr_failed_pages`；粒度 = 材料 × need，页明细进 payload。
- **不做会怎样**：两周后整张清单被无视，等于没有。
- **反例**：不要照搬页级候选——164 页会炸成几百条，每条都要人点。

---

## 6. 明确不借（照搬后的具体链条）

1. **`reference_level` A/B/C/D + score**：上游 `display_code` 由它派生（初始 D → `D001`）。照搬链条：`D001` → `assignPack` 的 `type_name` → `CaseMaterial.type_name` → `archiveDocTypeOf` → `build_archive_name` → 卷宗文件名变 `1-D001 xxx（案名）V1_….pdf`；重排一次等级改一次名，`source_segment_ref`/下载入口/已归案材料全漂，而律师一定把字母读成"证据等级"。且上游自己 12/12 全是字面量 `D`，抄不到东西。
2. **材料级 `variants` + `primary_readable_variant_id` 原样**：撞三处——切/并段（一份材料切 6 段）、跨源合并段（指不出唯一材料）、人工编辑（改的是一段却记成整份被改）。
3. **`processing_runs` 强制 `candidate_id`**：上游 `apply_result` 在 candidate 已完成时 raise，而我们的语义是"随时重跑"（`runPdfTrack` 复用、`job_recovery` 自动重排、框选 OCR 都没有候选可填）。
4. **三份 Markdown 交付物**：脚本只产 `材料清单.md`，另两份要模型按模板手写 → 磁盘上出现第一份"手抄的正文树"。
5. **「每次扫描前重建 work」**：会删掉唯一一份 `segments_md.json` 和已付费的 `ocr_cache`，下次识别整本重花钱。
6. **`archive/` `work/` 目录形状**：只借"元数据/工作副本分离"这条原则；且上游默认落在隐藏目录导致解包子项被静默跳过（6→12），不能当实现范本。
7. **能力中立原教旨（不检测文字层）**：等于放弃零成本电子页 + 坐标。
8. **`material_sets`**：与 `rail-derived.groupsOf` 争同一展示位；"待人工复核"应进候选队列（L7）。

本轮不列入（证据不足，非"不借"）：capability 与供应商分层（无实测缺口）、`display_code` 编号层（无消费方）、静态 dry-run 文件（应改成 UI preflight）。

---

## 7. 待主人拍板

1. **评分/展示口径**：只喂 `draft_state` 还是允许读 `summary_payload`？Q05/Q08/Q09 的及格线只能靠 summary 满足 —— 这决定了要不要把 `inconsistencies` / `layout_unavailable_reason` / judge 的 `reason` **结构化落草稿**。
2. **默认版面策略**：`constants.ts`/`store.ts` 默认 `layout`，`api/pdf-split.ts` 兜底 `fast_text`，`DISPATCH.md` 写"`fast_text` 默认"——以代码还是文档为准（直接影响 Q05 的标准答案与计费观感）。
3. **29 页无坐标**：只提示（本报告建议）还是做成归案阻断（会锁死 3 份 blocks 为 0 的老草稿）。
4. **正文存储归属**：把 `Segment.md` 迁到「材料级可读变体」（会动 `draft_state`、`store.open`、`material_draft_md_service`、列表 7 个 resolver），还是先只加 `schemaVersion` 小步走。
5. **段 id 是否改为后端签发**（会动 `draft/seg-id.ts` 全部调用点、`source_segment_ref` 查找、旧草稿迁移）——L3 的 `legacyIds` 依赖这个决定。

---

## 8. 落地状态（2026-12-10，同分支已实现）

七条全部落地，另加两处「写完但没接线」的收尾。过程中推翻了简报里的三个判断，记在最后一列。

| 项 | 状态 | 落点 | 实施中修正的地方 |
|---|---|---|---|
| L1 页级来源 + 无坐标原因 | ✅ | `page_quality_summary.py`（3 键恒存在）→ `readPageQuality` → `SegmentPageHint` | 成因从 3 码变 **4 码**：加了 `text_layer`——「开了补版面才有框」的正是它，说成「本地 OCR」会误导 |
| L2 坐标/正文覆盖对账 | ✅ | `draft/coverage.ts` → `use-assign-launch` | 阻断口径收紧：只拦「有 `splitRef`、`md` 空、且同包另有段有 md」；否则纯扫描包与旧任务永远归不了案 |
| L3 运行链 | ✅（只用既有端点） | `use-run-info` + `ReaderTopBar` 的 `RecognitionRun` | 复用既有 `GET /jobs/{id}`，**不加新端点**；只对带 `splitRef` 的新草稿显示 |
| L4 跳过必留痕 | ✅ | `convert_to_material_pack` + 公开投影 + 收件箱徽标 | 公开投影只下发**异常类名**（`{at, code}`），消息体含签名地址不能外发 |
| L5 按 sha256 复用 | ✅ | 上传 meta + `summary_payload.source_sha256` + `find_reusable_job` | **不加数据库列**（迁移需单独授权），走 jsonb |
| L6 `schemaVersion` | ✅ | `migrateDraft` 收口三件套，`store.open` 只调它 | — |
| L7 待办可关闭 | ✅ | `draft/review-marks.ts` + `DocTodoDrawer` | 粒度只到清单条目，**不做页级候选**（164 页会炸成几百条） |

**验证**：后端 `message_hub/ + pdf_splitting/` 全绿；前端受影响 16 个测试文件 **384 passed**；`tsc -b` 干净；`ruff` 全绿。
**遗留（不在本轮）**：存量附件没有 `sha256`，复用退回旧口径；29 页无坐标只提示不阻断；更早的草稿没有 `splitRef`，识别记录不显示。

## 附：复现

```bash
export PGOPTIONS='-c default_transaction_read_only=on'    # 全程只读
# 旗舰 job：无坐标页 == 本地 OCR 页（集合相等 True）
python3 - <<'PY'
import json
p='/Users/huangsong21/Downloads/Coding/AI/FachuanHybridSystem/backend/apiSystem/media/pdf_splitting/jobs/f93635cb-cd90-49af-a0e3-a9ebee04396a/analysis/'
pages=json.load(open(p+'pages.json')); src={x['page_no']:x['source_method'] for x in pages}
segs=json.load(open(p+'segments_md.json'))
bbox={b['page'] for s in segs for b in (s.get('positioned') or []) if isinstance(b.get('page'),int)}
print(len(src), len(bbox), (set(src)-bbox)=={n for n,s in src.items() if s=='ocr'})
PY
# 草稿键面 census：schemaVersion / manualEdit / mdDrift / pagesUnknown 全为 0
psql -d fachuan_dev -tAc "select count(*) from message_hub_inboxmessage where draft_state ? 'schemaVersion'"
# 链：job.pack_message_id 2/11；草稿 splitRef 48/112 段（2/9 份）
psql -d fachuan_dev -tAc "select count(*) filter (where pack_message_id is not null), count(*) from pdf_splitting_pdfsplitjob"
```

上游实跑：`/tmp/legal-skills/skills/legal-material-organizer/scripts/{scan_materials,material_processing_handoff,check_material_manifest}.py`，
混合包与全部命令见 `/tmp/lmo-eval/A-upstream.md`。
