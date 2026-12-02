import { ChevronRight } from 'lucide-react'

import type { DealCase } from '../../../types'
import { CONNECTOR_PX, shortCaseNumber } from './lane-model'
import { StateDot } from '../ui'

/**
 * 上一格 → 这一格之间的程序链接（线 + 方向箭头）。
 *
 * 长度与节点内边距同源（`CONNECTOR_PX`），否则不是戳进左邻边框就是差一截。
 * 箭头用 lucide 的 chevron 而不是自绘三角：全站的方向指示都是这一个字形，
 * 为 8px 的三角另立一套形状不值得，读者也认不出是同一件事。
 */
function ChainLink() {
  return (
    <span
      aria-hidden
      className="absolute top-1/2 flex -translate-y-1/2 items-center"
      style={{ left: -CONNECTOR_PX, width: CONNECTOR_PX }}
    >
      <span className="h-px flex-1 bg-muted-foreground/35" />
      <ChevronRight className="size-[9px] flex-none text-muted-foreground/45" strokeWidth={2.5} />
      <span className="h-px flex-1 bg-muted-foreground/35" />
    </span>
  )
}

/**
 * 程序图上的一格：这条泳道在这个程序阶段上的一个案件。
 *
 * ═══ 与旧树叶子行的差别 ═══
 * 旧叶子把「阶段 · 状态 · 案号 · 机构」摊成一行，中段留出一大片空白。这里换成
 * 两行小卡：首行 = 案号 + 状态（身份与它是不是还在跑），次行 = 机构 · 收案日。
 * 列宽跟着视口伸缩，所以**身份信息必须独占首行**——一旦把日期也塞进首行，
 * 1200px 以下的视口会把案号截成「（2026…」，等于把唯一的定位依据丢了。
 * 机构与日期天生可以自然截断，放次行不抢位置。
 *
 * ═══ 首行不写阶段名 ═══
 * 列头已经写了。同一句话在列头和每格里各来一遍，读者会以为两者说的是两件事。
 * 只有**同列多案**（分叉，例如按被执行人分立的两个执行）才补一个阶段前缀，
 * 因为那时两格并排，光看案号分不出它们同属哪个阶段。
 *
 * ═══ 已结为什么整格褪色而不是打勾 ═══
 * 一屏里九成的格子都结了时，满屏绿勾只是噪音；褪色让「还在动的」自己浮出来。
 * 与案件卡「已结段整段压灰」同一套判断，不另立一种表达。
 */
export function OverviewCaseNode({
  c,
  stageHint,
  linked,
  compact,
  warn,
  onJump,
}: {
  c: DealCase
  /** 同列多案时补的阶段前缀；单案时为 undefined */
  stageHint?: string
  /** 与左邻是否连一条程序线（上一列这条线上真有案件） */
  linked: boolean
  /** 阶段列过密：降为窄卡（案号短形态 + 日期），完整信息退到 title */
  compact: boolean
  /** 程序序待核（详见 `sequenceWarnings`）：左缘加一道黄杠，不改宽度、不另造一种卡 */
  warn: boolean
  onJump: (caseId: number) => void
}) {
  const done = c.done
  // 37.5% 的真实案件没录案号。这里**不回落到案名**：单案泳道的左标签已经写着案名，
  // 同一句话在标签和格子里各来一遍，读者会去找两者的差别。缺就写缺——律师看到
  // 「案号待补」会去补，看到「—」只会以为渲染坏了。
  const ref = c.numbers[0] ?? ''
  // 紧凑形态里案号、机构、日期都被折叠掉了，完整信息只能挂在 tooltip 上；
  // 卡片形态本来就全看得见，title 保持「跳到 X」这一句——既有用例按这个字符串精确匹配。
  const compactTip = [c.name, ref, c.auth, c.from].filter(Boolean).join('\n')
  // 黄杠而不是红框：全站唯一的红只给「今天」，档位见 `lib/tone.ts`（黄 = 待处理·警告）
  const warnBar = warn ? ' before:absolute before:top-1.5 before:bottom-1.5 before:left-0 before:w-[2px] before:rounded-full before:bg-status-yellow before:content-[""]' : ''

  if (compact) {
    return (
      <button
        type="button"
        onClick={() => onJump(c.id)}
        title={'跳到 ' + compactTip}
        className={
          'relative flex w-full min-w-0 cursor-pointer flex-col justify-center gap-px rounded-[7px] border px-1.5 py-[3px] text-left transition-colors' +
          warnBar +
          ' ' +
          (done
            ? 'border-border-light bg-secondary hover:border-border'
            : 'border-border bg-card shadow-[0_1px_2px_rgba(0,0,0,0.045)] hover:border-foreground/35 hover:bg-secondary/25')
        }
      >
        {linked && <ChainLink />}
        <span className="flex min-w-0 items-center gap-1">
          <StateDot state={done ? 'done' : 'cur'} size={6} />
          <span
            className={
              'min-w-0 flex-1 truncate text-[11px] font-[620] tabular-nums ' +
              (done ? 'text-muted-foreground' : 'text-secondary-foreground')
            }
          >
            {ref ? shortCaseNumber(ref) : '案号待补'}
          </span>
        </span>
        <span className="min-w-0 truncate pl-[10px] text-[10px] text-muted-foreground/75 tabular-nums">
          {c.from || c.st}
        </span>
      </button>
    )
  }

  return (
    <button
      type="button"
      onClick={() => onJump(c.id)}
      title={'跳到 ' + c.name}
      className={
        '@container relative flex w-full min-w-0 cursor-pointer items-center gap-2 rounded-[9px] border px-2.5 py-[7px] text-left transition-colors' +
        warnBar +
        ' ' +
        (done
          ? 'border-border-light bg-secondary hover:border-border'
          : 'border-border bg-card shadow-[0_1px_2px_rgba(0,0,0,0.045)] hover:border-foreground/35 hover:bg-secondary/25')
      }
    >
      {linked && <ChainLink />}

      <StateDot state={done ? 'done' : 'cur'} size={7} />

      <span className="flex min-w-0 flex-1 flex-col gap-px">
        <span className="flex min-w-0 items-baseline gap-1.5">
          {stageHint && (
            <span className="flex-none text-[10px] font-[600] text-muted-foreground/70">{stageHint}</span>
          )}
          <span
            className={
              'min-w-0 flex-1 truncate text-[11.5px] font-[620] tabular-nums ' +
              (done ? 'text-muted-foreground' : 'text-secondary-foreground')
            }
          >
            {ref || <span className="text-[10.5px] font-[500] text-muted-foreground/55">案号待补</span>}
          </span>
          {/* 状态贴在首行右端。窄格子里它让位：格子小于 215px 时这句会挤掉 33px 的案号，
              而状态本来就由「整格深浅 + 左侧状态点 + 图例」三重表达，文字是加强不是唯一通道。
              判据用容器查询而不是视口断点——格宽取决于列数与侧栏，与视口不是一一对应。 */}
          <span
            className={
              'hidden flex-none text-[10px] @min-[215px]:inline ' +
              (done ? 'text-muted-foreground/60' : 'font-[600] text-foreground/70')
            }
          >
            {c.st || '—'}
          </span>
        </span>
        {/* 机构 · 收案日放在同一行：列宽随视口伸缩，塞两栏时窄屏会把案号截成「（2026…」，
            而机构与日期天生可以自然截断，不抢身份信息的位置 */}
        <span className="min-w-0 truncate text-[10.5px] text-muted-foreground/85">
          {c.auth || c.cause || '—'}
          {c.from && <span className="tabular-nums"> · {c.from}</span>}
        </span>
      </span>
    </button>
  )
}
