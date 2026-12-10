# 贡献与致谢

感谢每一个为法穿SI 提供建议、素材、测试与实务反馈的朋友。提样例时请勿上传真实当事人材料，用脱敏或虚构的样本。

## 支持项目

<table>
<tr>
<td align="center">
  <strong>微信赞赏</strong><br>
  <img src="backend/apps/core/static/core/images/赞赏码.png" width="120">
</td>
<td align="center">
  <strong>关注公众号</strong><br>
  <img src="backend/apps/core/static/core/images/法穿公众号.jpg" width="120">
</td>
</tr>
</table>

**加密货币捐赠**

| 币种 | 地址 |
|:---|:---|
| USDT (TRC20) | `TYs89x2uz1Qf7vALBboKcSFsZiP3J5T4h2` |
| 比特币 | `bc1p39an4kulcgl8celc23zd6yjv3j29uctgkt7szaxlljwjlfsq6eqll7kk8` |

## 致谢

**刘成律师** · [案件看板 CaseBoard](https://ajkb.app/)<!-- privacy-allow：作者在其公开站点署名，非当事人信息 -->

上海邦信阳律师事务所合伙人，公众号「零代码法律人」主理人——一边办民商事案件，一边把办案经验做成律师真能用的软件。<!-- privacy-allow：作者在其公开站点与公开报道中自述的执业信息，非当事人信息 -->

法穿开始引入 [pi](https://github.com/earendil-works/pi-coding-agent) 的起点就在这份案件看板：他让「一个执业律师一边办民商事案件、一边把办案经验做成律师真能用的软件」这件事有了可触的样本，也让 `pi` 这条路线第一次摆到我们面前。此后本系统的 agent 运行时、工具与技能的组织方式，以及对「把实务里的确定性写进软件」这条取舍的坚持，都受益于这份先行。

**缪奇川律师** · [new-litigation-visualization](https://github.com/MiaoQichuan/new-litigation-visualization)（GitHub `MiaoQichuan`）<!-- privacy-allow：开源作者公开署名，非当事人信息 -->

「把法律画出来」——给法律人的诉讼可视化工具集，八个模块：重画、时间轴、关系图、大事记、对抗图、图表、课件、案件看板。照录原文、每项可追溯、脚本算图、不联网。

项目详情页（`/projects/:id`）顶部那张「诉讼程序图」——**案组（泳道）× 程序阶段（列）**的二维网格——在信息组织与视觉语言上参考了该项目：用泳道承载语义而不画斜向树枝、让同一列只表示同一件事、用发丝线而不是加粗来表达层级、每个符号都必须配图例。他那套「把法律画出来」的取舍也直接影响了本系统程序图的降级规则——**宁可换形态，不截断文字；宁可留白，不编造数据**。

**杨卫薪律师** · [legal-skills](https://github.com/cat-xierluo/legal-skills)（GitHub `cat-xierluo`）<!-- privacy-allow：开源作者公开署名，非当事人信息 -->

面向法律人的 Skills 集合——把执业里反复发生的材料整理、检索、分析流程，写成可复用的技能。

其中 `legal-material-organizer` 对材料预处理影响最深。我们把它真跑在混合材料包上、再用盲测题集给我方与它各打分，最后只借**契约与闭环纪律**，不照搬交付形态：页级取字来源与「这页为什么没有坐标」必须落盘、覆盖对账按坐标与正文算而不是按页数、被跳过的材料与附件必须留痕、「已完成」必须挂得上产物证据。他「先入库，再分析」的边界，也成为本阶段的产品红线——**材料可以被整理和标注，判断留给律师。**
