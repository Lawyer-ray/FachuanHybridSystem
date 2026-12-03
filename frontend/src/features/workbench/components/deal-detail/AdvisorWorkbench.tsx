/**
 * 非诉线 C · 常年顾问工作台：服务期 + 逐月事项 + 续签建议。
 *
 * 常法合同卖的是「这一年随时找我」，所以这一屏要回答的是「服务期走了多少、
 * 每个月做了多少事、要不要续签」。
 *
 * ═══ 2026-11 收口：演示数据全部下线 ═══
 * 这一屏此前是纯录屏用的演示版面——汇总条读 `DEMO_NL3_SERVICE_STATS`（写死的
 * 「本月 8 项 / 18.5h / 配额 92%」），另有 16 条假事项、7 条假风险、6 次假回访，
 * 两个动作按钮跑的是写死的进度脚本。其中：
 *
 *   · **配额/工时** — 后端既没有工时台账也没有配额字段，整块删除；
 *   · **风险清单 / 满意度回访** — 后端无表无端点，整卡删除（要恢复请先建表，
 *     不要在前端写死）；
 *   · **服务事项清单** — 删除：页面下方 `ServiceItemStream` 已经在渲染**真的**
 *     事项流（扫合同文件夹 `2-办案/`），再摆一份假的就是同屏打架；
 *   · **两个动作按钮** — 删除：生成月报 / 归档事项都没有后端端点，点了只会弹
 *     一句假成功。
 *
 * 留下的每一格数字都能追到源头：合同起止日（`deal.from` / `deal.to`）、
 * 合同固定收费（`deal.amountNum`）、合同文件夹里的事项目录（`items`）。
 */

import type { WorkbenchDeal } from '../../types'
import type { ServiceItem } from './ServiceItemStream'
import { SectionHead, StatCell, StatStrip } from './nonlit/nonlit-stat'
import { AdvisorRenewCard } from './nonlit/advisor/advisor-renew-card'
import { AdvisorTermCard } from './nonlit/advisor/advisor-term-card'
import { buildRenewSuggestion, itemTally, monthCounts, serviceTerm, termMonths } from './nonlit/advisor/advisor-domain'
import { canDrawTermBar } from './detail/term-domain'
import { parseTermFromName } from './term-from-name'
import { Card } from './ui'

export function AdvisorWorkbench({ deal, items, today }: { deal: WorkbenchDeal; items: ServiceItem[]; today: string }) {
  /**
   * 起止日：**合同字段优先**，字段空着才看名称里写没写区间。
   *
   * 实测 70 份非诉/顾问合同有 27 份 `end_date` 为空，其中一部分律师把区间写在了
   * 合同名里（「…2026-2027顾问专项（2026年4月28日至2027年4月27日）」）。这类合同
   * 若只看字段，整屏只剩空态；用名称里的区间能救，但必须标清「名称推断」——
   * 名字不是合同要素字段，可能与正式合同有出入。
   */
  const nameTerm = parseTermFromName(deal.client)
  const from = deal.from || nameTerm?.from || ''
  const to = deal.to || nameTerm?.to || ''
  /** 到期日是不是从名称推断来的（只有这一项会被推断，起始日几乎都填了） */
  const inferredEnd = !deal.to && !!nameTerm?.to

  const term = serviceTerm(from, to, today)
  const tally = itemTally(items)
  const bars = monthCounts(items, termMonths(from, to))
  const suggestion = buildRenewSuggestion({ term, tally, baseFee: deal.amountNum, endDate: to })

  return (
    <div className="flex flex-col gap-3">
      <Card className="px-[18px] py-[15px]">
        {/* 数据口径从卡内正文挪进 `title`：那一段「2-办案/ 下的日期目录…系统里还没有工时台账」
            是写给维护者看的实现说明，占掉卡里一整行、还把读者的注意力从五个数字上引开。 */}
        <SectionHead
          title="顾问工作台"
          hint="服务期 · 事项量 · 交付率 · 续签"
          action={
            <span
              className="text-[10.5px] text-muted-foreground/70"
              title="事项与交付物从合同文件夹读取（2-办案/ 下的日期目录），与下方「服务事项」同一数据源；合同起止日与收费取自合同本身。本页不显示工时与配额——系统里还没有工时台账。"
            >
              数据口径
            </span>
          }
        />
        <StatStrip className="mt-3 grid-cols-2 sm:grid-cols-5">
          <StatCell
            label="合同剩余"
            value={term ? (term.expired ? '已届满' : `${term.remainDays} 天`) : '未设置'}
            tone={!term ? undefined : term.expired ? 'red' : term.remainDays < 90 ? 'yellow' : 'green'}
          />
          <StatCell
            label="服务期已用"
            value={term ? `${term.usedDays}/${term.contractDays} 天` : '—'}
          />
          <StatCell label="累计事项" value={`${tally.total} 项`} />
          <StatCell
            label="交付率"
            value={tally.total > 0 ? `${tally.deliveredPct}%` : '—'}
            tone={tally.total === 0 ? undefined : tally.deliveredPct >= 80 ? 'green' : 'yellow'}
          />
          <StatCell label="待交付" value={`${tally.doing} 项`} tone={tally.doing > 0 ? 'yellow' : undefined} />
        </StatStrip>
      </Card>

      <AdvisorTermCard
        term={term}
        from={from}
        to={to}
        bars={bars}
        totalItems={tally.total}
        inferredEnd={inferredEnd}
        /* 页顶周期轴画得出来时，卡内不再画第二条进度条（同一件事两遍）。
           判据取自 NonLitTermBar 自己的渲染条件，避免两处口径漂移 */
        topBarShown={canDrawTermBar(deal.from, deal.to)}
      />

      <AdvisorRenewCard suggestion={suggestion} />
    </div>
  )
}
