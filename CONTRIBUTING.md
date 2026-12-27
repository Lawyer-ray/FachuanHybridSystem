# 贡献与致谢

感谢每一个为法穿SI 提供建议、素材、测试与实务反馈的朋友。提样例请勿上传真实当事人材料，请用脱敏或虚构样本。

## 支持项目

| 微信赞赏 | 关注公众号 |
|:---:|:---:|
| <img src="backend/apps/core/static/core/images/赞赏码.png" width="120"> | <img src="backend/apps/core/static/core/images/法穿公众号.jpg" width="120"> |

| 币种 | 地址 |
|:---|:---|
| USDT (TRC20) | `TYs89x2uz1Qf7vALBboKcSFsZiP3J5T4h2` |
| 比特币 | `bc1p39an4kulcgl8celc23zd6yjv3j29uctgkt7szaxlljwjlfsq6eqll7kk8` |

## 致谢

**刘成律师** · [案件看板 CaseBoard](https://ajkb.app/)<!-- privacy-allow：作者在其公开站点署名，非当事人信息 --> —— 上海邦信阳律师事务所合伙人、公众号「零代码法律人」主理人<!-- privacy-allow：作者在其公开站点与公开报道中自述的执业信息，非当事人信息 -->。法穿引入 `pi` 的起点就在这份案件看板：此后 agent 运行时、工具与技能的组织方式，以及对「把实务里的确定性写进软件」的取舍，都受益于这份先行。

**缪奇川律师** · [new-litigation-visualization](https://github.com/MiaoQichuan/new-litigation-visualization)（GitHub `MiaoQichuan`）<!-- privacy-allow：开源作者公开署名，非当事人信息 --> —— 「把法律画出来」的诉讼可视化工具集。项目详情页的「诉讼程序图」（案组泳道 × 程序阶段列）参考其信息组织与视觉语言，其取舍也成了程序图的降级规则：**宁可换形态，不截断文字；宁可留白，不编造数据。**

**杨卫薪律师** · [legal-skills](https://github.com/cat-xierluo/legal-skills)（GitHub `cat-xierluo`）<!-- privacy-allow：开源作者公开署名，非当事人信息 --> —— 面向法律人的 Skills 集合。其 `legal-material-organizer` 影响最深：我们借鉴了它的**契约与闭环纪律**，交付形态按本产品取舍、不照搬——页级取字来源与「这页为什么没有坐标」必须落盘、覆盖对账按坐标与正文算、被跳过的材料必须留痕、「已完成」必须挂得上产物证据。其「先入库，再分析」的边界也是本阶段产品红线：**材料可以被整理和标注，判断留给律师。**

**Tracy** · [DataInfra-RedactionEverything](https://github.com/TracyWang95/DataInfra-RedactionEverything)（GitHub `TracyWang95`）<!-- privacy-allow：开源作者公开署名，非当事人信息 --> —— 本地优先的非结构化数据脱敏工作台。我们的材料预处理与文书识别链路是在对它的对照分析和全仓精读之后，参考并移植了它的**判据与部分实现做法**，并非完全独立实现；它是对应的参考实现，在此如实致谢。其许可限个人使用，律所生产部署落在其商业授权范围内——我们如实记下这一授权边界，具体授权与合规安排另行确认。下面这些是我们沿用其判据的地方，即把「机器没把握」写成可判定的闸门：

- **有字 ≠ 可用**（他的「检测器空结果 ≠ 已脱敏」）：OCR 整页复读或空返回按页退化处理（`split/page_degeneracy.py`）；链路降级记 `degraded`，两引擎对不上记 `review_flags` 并上屏「需人工核对」。
- **看不清就留空**：VLM 转写遇印章遮挡用 □，且与本地 OCR 做数字锚点交叉校验，不吻合挂 `vlm_anchor_mismatch`——这些字直接驱动期限计算。
- **证不出就保守**：拿不到页尺寸不画框（`split/bbox.py`）、列不出网格返回 `None`、续页只按版面与结构事实判断合并，宁可少合不误合。
- **量出来，不推算**：表格格子必须取 OCR/墨线量到的几何，不用「表格框 ÷ 行列数」均分。
- **两条路径同形**：本地与云端解析必须产出同一份 `PageDescriptor.layout`（块类型走一张表、坐标统一千分比），形状知识只写一处。
- **阈值要有物理含义**：页内切点必须由可数版面事实构成（标题块 + 上方有正文 + y 过页中位线），缺一不切，宁可少切不误切。

另有三条工程纪律进了必经链：上传按文件头校验内容与扩展名相符、模型吐出的坏 JSON 先做语法级修补而非整轮重问、导出包内同名条目必须去重。

他真正的壁垒不是写得更多，而是**把不确定性变成可判定、且失败方向恒定指向更保守的闸门**——这正是「机器先看一遍、律师再核一遍」这类产品最缺的一层。
