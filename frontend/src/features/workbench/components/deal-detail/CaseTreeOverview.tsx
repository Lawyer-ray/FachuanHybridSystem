import { useMemo, useState } from 'react'
import { TriangleAlert } from 'lucide-react'

import type { DealCase } from '../../types'
import { caseBranches } from './detail-domain'
import { Card, StateDot } from './ui'
import { buildLanes, sequenceWarnings, stageColumns } from './overview/lane-model'
import { OverviewLane } from './overview/OverviewLane'
import { OverviewStageAxis } from './overview/OverviewStageAxis'

/**
 * 项目总览：**一张诉讼程序图**（案组泳道 × 程序阶段列）。
 *
 * ═══ 为什么从「缩进树」改成「泳道图」 ═══
 * 旧版是一棵缩进的文字树：线索靠左侧竖线，程序链是「一审 → 二审 → 执行」一串
 * 字符串，案名与法院分居两端、中段一大片空白。它能回答「有哪几个案子」，
 * 答不了律师最先问的那句——**「这几桩事分别走到哪一步了？」**
 * 一排文字里，「走到二审」和「停在一审」的区别只有一个 7px 的小圆点。
 *
 * 换成图之后，**阶段变成列**：所有线的二审落在同一条竖线上，谁走到哪儿、
 * 谁还停着，是空间关系而不是读出来的。这是甘特图/泳道图的同一套道理，
 * 也是法律图表里「同一列同一义」的基本纪律。
 *
 * ═══ 横轴是「程序阶段」，不是「时间」 ═══
 * 库里 39% 案件的 `start_date` 等于建案当天（建案表单默认今天），拿它当时间尺
 * 会把同一天立案的三个案子排成一堆、把真实的先后顺序抹掉。`STAGE_ORDER` 天生
 * 有序，不需要伪造时间的可信度。日期仍然逐格显示（右对齐），但那只是标注，
 * 不参与定位。
 *
 * ═══ 与下方案件卡的分工不变 ═══
 * 这里是**索引**（一眼看全 + 点哪跳到哪），案件卡是**详情**（当事人 / 日志 / 材料）。
 * 索引只放定位用的阶段、案号、机构、收案日，不复制卡里的内容。
 */
export function CaseTreeOverview({ cases, onJump }: { cases: DealCase[]; onJump: (caseId: number) => void }) {
  const branches = useMemo(() => caseBranches(cases), [cases])
  const columns = useMemo(() => stageColumns(branches), [branches])
  const lanes = useMemo(() => buildLanes(branches, columns), [branches, columns])
  const warnings = useMemo(() => sequenceWarnings(branches), [branches])
  const warnIds = useMemo(() => new Set(warnings.map((w) => w.caseId)), [warnings])
  const done = cases.filter((c) => c.done).length
  /** 折叠的是「泳道」，用线首案的 id 作键（线本身没有 id） */
  const [closed, setClosed] = useState<ReadonlySet<number>>(() => new Set())
  const toggle = (key: number) =>
    setClosed((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  return (
    <Card className="mb-[18px] max-[680px]:overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-5 pt-[13px] pb-1.5 max-[680px]:px-3.5">
        <span className="text-micro font-[650] tracking-[0.07em] text-muted-foreground/70">诉讼程序图</span>
        <span className="text-body font-[620] tabular-nums">{cases.length} 个案件</span>
        <span className="text-small text-muted-foreground tabular-nums">
          {cases.length - done} 在办 · {done} 已结
        </span>
        {/* 图例：色点语义必须写出来，否则读者只能猜 7px 的实心/空心哪个是结了的 */}
        <span className="ml-auto flex items-center gap-3 text-micro text-muted-foreground/80">
          <span className="flex items-center gap-1">
            <StateDot state="cur" size={7} />
            在办
          </span>
          <span className="flex items-center gap-1">
            <StateDot state="done" size={7} />
            已结案
          </span>
        </span>
      </div>

      {/* 窄屏横向滚动而不是把列压扁：压扁到 80px 一格时，案号会截成两三个字，
          图就只剩花边。宽度下限由网格自己的 `minmax(190px, …)` 撑着，这里只负责滚动。 */}
      {/* 区域名用 group 不用 tree：tree 的必备后代是 treeitem/group，这里一个都没有，
          读屏器只会念「树，0 项」；也没有树要求的 ↑↓←→ 漫游焦点（那是缩进树时代的残留）。 */}
      <div role="group" tabIndex={0} aria-label="项目总览" className="overflow-x-auto px-5 pb-[11px] max-[680px]:px-2">
        <div>
          <OverviewStageAxis columns={columns} />
          {lanes.map((lane) => (
            <OverviewLane
              key={lane.key}
              lane={lane}
              columns={columns}
              closed={closed.has(lane.key)}
              warnIds={warnIds}
              onToggle={() => toggle(lane.key)}
              onJump={onJump}
            />
          ))}
        </div>
      </div>

      {/* 图只照着数据画，数据错了它也画得漂漂亮亮——所以把「按常规不该同时出现」的
          串行关系摆到台面上。说「待核」不说「错误」：共同诉讼未上诉被告部分、先予执行、
          执行异议之诉都是合法例外，判断权在律师（与 «模型不下结论» 同一条取舍）。 */}
      {warnings.length > 0 && (
        <div className="flex gap-1.5 border-t border-border-light px-5 py-2 max-[680px]:px-3.5">
          <TriangleAlert className="mt-[2px] size-3 flex-none text-status-yellow-fg" strokeWidth={2.2} />
          <div className="flex min-w-0 flex-col gap-0.5">
            {warnings.map((w) => (
              <p key={w.caseId} className="text-meta leading-[1.5] text-muted-foreground">
                <b className="font-[620] text-secondary-foreground">程序序待核</b>
                {'：' + w.stage + '的前提是生效裁判，但这条线的前序「' + w.blockerStage + '」仍在办'}
                <span className="text-muted-foreground/70">{' — ' + w.blockerName}</span>
              </p>
            ))}
          </div>
        </div>
      )}
    </Card>
  )
}
