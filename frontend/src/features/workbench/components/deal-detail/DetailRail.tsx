import { toast } from 'sonner'

import { EmptyBlock } from '@/components/shared/AsyncState'
import { copyText } from '@/lib/clipboard'
import type { DealContact, DealTeamMember, WorkbenchDeal } from '../../types'
import type { Deadline } from './detail-domain'
import { dueDays, dueLabel, dueTone, dueToneLabel } from './detail-domain'
import { RailFacts, RailParties, RailSupps } from './RailArchive'
import { RailFees } from './RailFees'
import type { FolderEntryMutation } from './folder-tree-types'
import { ContractFolderSection } from './ContractFolderSection'
import { Card, CopyText, DueGlyph, RailAction, RailSection } from './ui'

/**
 * 右栏合同卡：期限（未来预警，红色只给「今天」）· 当事人 · 法院联系人 · 律师 ·
 * 收费（统计条 + 逐笔收款）· 补充协议 · 合同要素。合同层面的信息全在这张卡里，
 * 左列只放案件程序链。
 * 不做 sticky：卡片常比视口高，钉住就得卡内滚动，收费/合同要素会被裁在看不见的地方；
 * 随页面流动才能一眼看全。
 *
 * **卡片里不再装文档**。此前 `folderPreview` 让 OnlyOffice 长在这张卡的肚子里：
 * 为了放下 A4 正文只能把**整张档案卡**拉到 720–780px，期限/当事人/收费被摊成
 * 一排空行，侧边栏看着像被人硬拽宽了；而卡里那点高度（70vh 再扣 DS 工具栏）
 * 连一页都放不下。现在文档由 DealDocLayout 当独立一栏渲染，档案卡永远窄。
 *
 * **为什么按主题拆成三张卡**（不再是一张通高卡）：宽屏收窄容器后右栏约 400px，
 * 六节摞成一张 1000px+ 的通高窄卡，与左栏短卡并排时读成一根贴边的长孤柱。
 * 拆卡沿用同一套 `Card`/`RailSection`（节内分隔线不变）：
 * - 卡 1：期限 · 当事人 · 法院联系人 · 律师（谁、什么时候）
 * - 卡 2：收费 · 补充协议 · 合同要素（钱与合同事实）
 * - 卡 3：合同文件夹（绑定/改绑定/树浏览，自带独立 `Container`）
 * 三张卡仍在同一个右栏列（`<aside aria-label="项目档案">`）里，`space-y-[18px]`
 * 与左栏卡片间距同源；左列仍然只有案件链，不搬右栏内容（52 号定则）。
 */
export function DetailRail({
  deadlines,
  today,
  contactGroups,
  team,
  deal,
  moneyRows,
  onAddDue,
  onAddPayment,
  onMoneyChanged,
  showFolder = true,
  onOpenFile,
  onReviewFile,
  folderOwnerId,
  folderSelectedSubpath,
  onFolderMutated,
}: {
  deadlines: Deadline[]
  today: Date
  contactGroups: Array<{ group: string; rows: DealContact[] }>
  team: DealTeamMember[]
  deal: WorkbenchDeal
  moneyRows: Array<[string, string]>
  onAddDue: () => void
  onAddPayment: () => void
  /** 收费节里的写操作（发票关联/解除/上传）完成后刷新合同：开票金额与统计格都来自合同数据 */
  onMoneyChanged: () => void
  /**
   * 是否渲染事实卡里的「合同文件夹」一节。
   *
   * 诉讼页与常法非诉页传 true——文件夹是次要信息（主内容分别是程序链、服务事项流），
   * 放事实卡里合适。
   * 专项非诉页传 false：那份文件夹**独占右栏顶端一张卡**
   * （NonLitDetailPage 的 aside，ContractFolderSection 的 standalone 形态），
   * 事实卡里再画一棵就是同屏两份同样的树。
   */
  showFolder?: boolean
  /** 点文件夹里的文件 → 由详情页交给 DealDocLayout 的文档栏打开 */
  onOpenFile?: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  /** 「AI 审查」入口（仅 docx） */
  onReviewFile?: (f: { subpath: string; name: string }) => void
  /** 文件夹绑定的合同 id（默认用 deal.id；独立传是为了让调用方能绑定到别的委托） */
  folderOwnerId?: number
  /**
   * 当前预览中的 subpath：让树里那一行高亮，知道「看的就是这份」。
   *
   * **调用方必须按 kind 过滤**（`picked.kind === 'contract' ? picked.subpath : null`）：
   * 案件文件夹与合同文件夹都有 `1-立案材料/…` 这种同名路径，直接透传会亮错行，
   * 还会按它把合同树里的同名目录强行展开。
   */
  folderSelectedSubpath?: string | null
  /** 树内改名/删除 → 页面据此关掉正在预览的那份（见 FolderTree 的 onEntryMutated） */
  onFolderMutated?: (e: FolderEntryMutation) => void
}) {
  const copy = (text: string) => {
    void copyText(text).then(() => toast.success('已复制'))
  }

  return (
    <aside aria-label="项目档案" className="flex flex-col gap-[18px]">
      {/* 卡 1：时间与人物（期限 / 当事人 / 联系人 / 律师） */}
      {/* `id` 是页头「最近期限」chip 的滚动落点：卡 1 的第一节就是期限，落到卡顶即期限节顶 */}
      <Card id="rail-deadlines">
        <RailSection
          title="期限"
          action={
            deadlines.length > 0 ? <RailAction onClick={onAddDue}>＋ 新增</RailAction> : undefined
          }
        >
          {deadlines.length === 0 ? (
            /* 节内空态：共享件的居中内边距在 320px 右栏里太高，压成一行小字 */
            <EmptyBlock
              className="justify-start px-0 py-0 text-left text-small text-muted-foreground"
              action={<RailAction onClick={onAddDue}>＋ 新增期限</RailAction>}
            >
              暂无未来期限
            </EmptyBlock>
          ) : (
            deadlines.map((d) => {
              const tone = dueTone(d.due, today)
              const toneLabel = dueToneLabel(tone, dueDays(d.due, today) ?? d.daysLeft)
              const urgent = tone === 'today' || tone === 'overdue'
              return (
                <div key={d.key} className="grid grid-cols-[14px_1fr] py-1.5">
                  <span className="relative">
                    <DueGlyph tone={tone} label={toneLabel} className="absolute top-[6px] left-[3px]" />
                  </span>
                  <span className="min-w-0 pl-[7px]">
                    <span className={'block text-small leading-[1.5] ' + (urgent ? 'font-[640] text-status-red-fg' : 'text-secondary-foreground')}>
                      {d.typeLabel && (
                        <span className="mr-[5px] rounded-tag border border-border-light bg-secondary px-[5px] align-[-1px] text-micro font-[620] text-secondary-foreground">
                          {d.typeLabel}
                        </span>
                      )}
                      {d.content}
                    </span>
                    {/* 窄屏允许折行：到期文案 + 范围标签都是 nowrap 时，在 320–360 的
                        宽度里会顶出卡片边缘 */}
                    <span
                      className={
                        'mt-px block text-meta whitespace-nowrap tabular-nums max-[680px]:whitespace-normal ' +
                        (urgent
                          ? 'text-status-red-fg'
                          : tone === 'soon3'
                            ? 'text-status-yellow-fg'
                            : 'text-muted-foreground')
                      }
                    >
                      {dueLabel(d.due, today)} · {toneLabel}
                      <b className="ml-2 font-[620] text-muted-foreground">{d.scope}</b>
                    </span>
                  </span>
                </div>
              )
            })
          )}
        </RailSection>

        <RailParties deal={deal} />

        {contactGroups.length > 0 && (
          <RailSection title="法院联系人">
            {contactGroups.map((g) => (
              <div key={g.group}>
                <div className="mt-2 mb-[3px] text-meta font-[650] text-muted-foreground first:mt-0">{g.group}</div>
                {g.rows.map((r, i) => (
                  <div key={r.name + i}>
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-[3.5px] text-small">
                      <span className="font-semibold">{r.name}</span>
                      {r.role && <span className="text-meta text-muted-foreground">{r.role}</span>}
                      {r.phone && (
                        <span className="ml-auto flex items-baseline gap-1 whitespace-nowrap text-small font-[560] text-secondary-foreground tabular-nums">
                          {r.phone}
                          <CopyText text={r.phone} onCopy={copy} />
                        </span>
                      )}
                    </div>
                    {r.address && <div className="pb-1 text-meta leading-[1.6] break-words text-muted-foreground">{r.address}</div>}
                  </div>
                ))}
              </div>
            ))}
          </RailSection>
        )}

        {team.length > 0 && (
          <RailSection title="律师">
            {team.map((t) => (
              <div key={t.name + '|' + t.license} className="py-1">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-body">
                  <b className="font-[640]">{t.name}</b>
                  {t.primary && (
                    <span className="rounded-tag border border-border bg-secondary px-[5px] text-micro font-[620] text-secondary-foreground">
                      主办
                    </span>
                  )}
                  {(t.phone || (t.primary && deal.primaryPhone)) && (
                    <span className="ml-auto flex items-baseline gap-1 whitespace-nowrap text-meta text-muted-foreground tabular-nums">
                      {t.phone || deal.primaryPhone}
                      <CopyText text={t.phone || deal.primaryPhone} onCopy={copy} />
                    </span>
                  )}
                </div>
                {t.license && (
                  <div className="mt-px text-meta text-muted-foreground tabular-nums">执业证号 {t.license}</div>
                )}
                {t.firm && <div className="mt-px text-meta break-words text-muted-foreground">{t.firm}</div>}
              </div>
            ))}
          </RailSection>
        )}
      </Card>

      {/* 卡 2：钱与合同事实（收费 / 补充协议 / 合同要素）。收费一节统一呈现：费用事实
          + 已收/已开票/未收统计 + 逐笔收款；此前「涉案与收费」与「收款」两张节紧挨着、
          已收款金额出现两遍。 */}
      <Card>
        <RailFees
          deal={deal}
          moneyRows={moneyRows}
          onAddPayment={onAddPayment}
          onChanged={onMoneyChanged}
        />
        <RailSupps deal={deal} />
        <RailFacts deal={deal} />
      </Card>

      {/* 卡 3：合同文件夹（绑定目录的树形浏览；标题行自带「新建」与「改绑定」，未绑定时给
          绑定入口）。专项非诉页不在这里渲染（那份树在右栏顶端独占一张卡，见 NonLitDetailPage）。
          点文件 = 交给详情页的文档栏打开（DealDocLayout），不再就地长在这张卡里。
          standalone：整卡只有这一节，不要卡内上分隔线。 */}
      {showFolder && (
        <Card>
          <ContractFolderSection
            contractId={folderOwnerId ?? deal.id}
            selectedSubpath={folderSelectedSubpath ?? null}
            onOpenFile={onOpenFile}
            onReviewFile={onReviewFile}
            onFolderMutated={onFolderMutated}
            standalone
          />
        </Card>
      )}
    </aside>
  )
}
