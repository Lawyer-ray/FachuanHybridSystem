import { CELL_PAD_PX, gridTemplate, type StageColumn } from './lane-model'

/**
 * 图的横轴：程序阶段列头。
 *
 * ═══ 它为什么必须有 ═══
 * 泳道图的价值全在「同一列 = 同一程序阶段」——所有线的二审排在同一条竖线上，
 * 一眼就能看出「哪条线走到二审了、哪条还停在一审」。没有列头，读者只会看到
 * 一堆左右散落的卡片，反而比旧的缩进列表更难读。
 *
 * ═══ 列头只写阶段名，不挂计数 ═══
 * 这条轴上唯一可靠的语义是程序顺序（`STAGE_ORDER`）。挂 `×N` 会被读成「同一阶段
 * 还差几个」（既有用例已明文禁止，详见 `lane-model.ts` 的 `StageColumn` 注释），
 * 挂日期/金额又会变成另一张图，而日期的可信度本来就不够（39% 是建案当天占位）。
 */
export function OverviewStageAxis({ columns }: { columns: StageColumn[] }) {
  return (
    <div
      className="grid items-end border-b border-border pb-1.5"
      style={{ gridTemplateColumns: gridTemplate(columns.length) }}
    >
      <div className="pb-0.5 text-[10.5px] font-[650] tracking-[0.07em] text-muted-foreground/70">
        案组 · 程序线
      </div>
      {columns.map((col, i) => (
        <div
          key={col.stage}
          className={'flex min-w-0 items-baseline ' + (i > 0 ? 'border-l border-border ' : '')}
          style={{ paddingLeft: CELL_PAD_PX, paddingRight: CELL_PAD_PX }}
        >
          <span className="min-w-0 truncate text-[11px] font-[650] tracking-[0.04em] text-muted-foreground">
            {col.stage}
          </span>
        </div>
      ))}
    </div>
  )
}
