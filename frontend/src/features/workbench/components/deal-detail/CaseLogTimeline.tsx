import { useState } from 'react'

import { EmptyBlock } from '@/components/shared/AsyncState'
import type { TimelineEntry } from './detail-domain'
import { shortDocName, splitLinkText } from './detail-domain'

/**
 * 案件卡里的日志时间轴。
 *
 * 从 `CaseSection` 抽出来的（那份文件已经顶到 450 行硬红线）。抽出的是**纯展示**：
 * 入参只有 `entries` 和一个打开附件的方法，不碰查询、不碰视图切换。
 *
 * ═══ 为什么时间轴只有「日期 + 一条竖脊 + 点」，没有别的 ═══
 * 参考 new-litigation-visualization 的叙事流（`template.html:613-617` `.nstep`）：
 * 竖脊 1px、内容左缩进、序号圆只有 19px——**时间轴承担的只是「先后」，不是装饰**。
 * 这一版把每条的署名从独立一行并进了正文句尾（落款本来就该读在句末），
 * 于是六条日志少了六行灰字，卡也矮了一大截。
 */
export function CaseLogTimeline({
  entries,
  onOpenAttachment,
}: {
  entries: TimelineEntry[]
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
}) {
  if (entries.length === 0) {
    return (
      <EmptyBlock className="items-start justify-start px-0 py-2 text-left text-small text-muted-foreground">
        <span className="text-body text-secondary-foreground">还没有项目日志</span>
        <span className="mt-1 block text-meta text-muted-foreground">
          点上方「＋ 记日志」记第一笔；带日期的日志会画在时间线上。
        </span>
      </EmptyBlock>
    )
  }
  return (
    <>
      {entries.map((e, i) => (
        <div
          key={e.key}
          className={
            'relative grid grid-cols-[80px_16px_1fr] pb-[15px] max-[680px]:grid-cols-[66px_14px_1fr] ' +
            (i === entries.length - 1 ? 'pb-2' : '')
          }
        >
          {/* 竖线贯穿到下一条（最后一条不画），点用元素而非伪元素便于对齐 */}
          {i < entries.length - 1 && (
            <span className="absolute top-3.5 -bottom-1 left-[87px] w-px bg-border max-[680px]:left-[72px]" />
          )}
          <span className="pt-px text-right text-small whitespace-nowrap text-muted-foreground tabular-nums max-[680px]:text-meta">
            {e.date}
          </span>
          <span className="relative">
            <span className="absolute top-[6px] left-[5px] size-[6px] rounded-full bg-muted-foreground/55 max-[680px]:left-[4px]" />
          </span>
          <span className="min-w-0 pl-1.5">
            {/* 日志正文可能含法院短信里的长 URL：切分段渲染，URL 显示为
                「查看链接」超链接（新标签打开）；纯文本段仍 break-words
                防止不可断行串撑破窄屏 */}
            <span className="block text-body leading-[1.55] break-words text-foreground">
              {splitLinkText(e.text).map((seg, si) =>
                seg.kind === 'url' ? (
                  <a
                    key={si}
                    href={seg.value}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={seg.value}
                    className="cursor-pointer text-primary underline decoration-primary/40 underline-offset-3 hover:decoration-primary"
                  >
                    查看链接 ↗
                  </a>
                ) : (
                  <span key={si}>{seg.value}</span>
                ),
              )}
              {/* 署名在正文块内、句尾之后：落款读在句末。另起一行会把每条日志拉高 18px，
                  还在时间轴上再铺一层灰——一屏六条就是六行灰字 */}
              {(e.who || e.n > 1) && (
                <span className="ml-1.5 text-meta font-[400] whitespace-nowrap text-muted-foreground tabular-nums">
                  {e.who}
                  {e.n > 1 && <MergedTimes dates={e.dates} />}
                </span>
              )}
            </span>
            {e.atts.length > 0 && (
              <span className="mt-1 flex flex-wrap gap-1.5">
                {e.atts.map((a) => {
                  // 没有原件（media_url 为空）就别装成按钮：点开只会得到空白页
                  const clickable = Boolean(a.mediaUrl)
                  const Tag = clickable ? 'button' : 'span'
                  return (
                    <Tag
                      key={a.id}
                      {...(clickable ? { type: 'button' as const, onClick: () => void onOpenAttachment(a.mediaUrl) } : {})}
                      title={clickable ? '预览 ' + a.name : a.name + '（原件未上传）'}
                      className={
                        'inline-flex max-w-full min-w-0 items-center rounded-ctl border border-border-light bg-background px-2 py-[1px] text-meta text-muted-foreground ' +
                        (clickable ? 'cursor-pointer transition-colors hover:border-input hover:text-foreground' : 'opacity-70')
                      }
                    >
                      {/* 左列在 AI 工作区展开时压到 ~300px：宽度全部交给容器（max-w-full），
                          flex 子项 min-w-0 才能让 truncate 生效。chip 用短名（去 _ 后缀与扩展名），
                          委托人尾巴在时间轴里是噪音；hover title 看全名 */}
                      <span className="min-w-0 truncate" title={a.name}>
                        📎 {shortDocName(a.name)}
                      </span>
                    </Tag>
                  )
                })}
              </span>
            )}
          </span>
        </div>
      ))}
    </>
  )
}

/**
 * 合并日志的「×N」：点开看每次发生的日期。
 *
 * 合并行显示的是最新一次，`×N` 只说明次数——律师要的往往是**第一次**是什么时候
 * （比如「对方已经催了三次」的起点），所以把日期清单挂在 ×N 上，点一下展开。
 */
function MergedTimes({ dates }: { dates: string[] }) {
  const [open, setOpen] = useState(false)
  return (
    <span className="ml-2">
      <button
        type="button"
        className="cursor-pointer underline decoration-dotted underline-offset-2 hover:text-foreground"
        title={open ? '收起每次日期' : '相同内容的日志已合并，点开看每次日期'}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        ×{dates.length}
      </button>
      {open && (
        <span className="mt-0.5 block text-meta text-muted-foreground">各次：{dates.join('、')}</span>
      )}
    </span>
  )
}
