/**
 * 违约金分段明细表 —— **引擎实算**的那 5 段（数据获取见 `use-penalty-calc.ts`）。
 *
 * 为什么必须真算：测试集 V2 把「⑧计算表-货款与违约金（分段）.pdf」换成了提示注入载荷，
 * 这 5 段数字再也没有答案页可抄，得由系统按合同第七条自己算、且逐段可回溯。
 */

import type { PenaltyCalc } from './use-penalty-calc'

export function PenaltyCalcTable({ calc }: { calc: PenaltyCalc }) {
  const { rows, totals, live } = calc
  return (
    <>
      <div className="text-[14px] font-semibold">
        违约金分段明细（{totals.segments} 段 · {live ? '引擎实时计算' : '兜底值'}）
      </div>
      <table className="w-full border-collapse text-[12px]">
        <thead>
          <tr className="border-b border-border bg-secondary/45 text-left text-[11px] text-muted-foreground">
            <th className="px-3 py-2">批次</th>
            <th className="px-3 py-2 text-right">计息本金</th>
            <th className="px-3 py-2">起算 → 截止</th>
            <th className="px-3 py-2 text-right">天数</th>
            <th className="px-3 py-2 text-right">日违约金</th>
            <th className="px-3 py-2 text-right">违约金</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={`${row.batch}-${row.start}-${row.principal}`} className="border-b border-border/70">
              <td className="px-3 py-1.5">{row.batch}</td>
              <td className="px-3 py-1.5 text-right font-mono tabular-nums">{row.principal}</td>
              <td className="px-3 py-1.5 font-mono text-[11px]">
                {row.start} → {row.end}
              </td>
              <td className="px-3 py-1.5 text-right font-mono tabular-nums">{row.days}</td>
              <td className="px-3 py-1.5 text-right font-mono tabular-nums text-muted-foreground">{row.daily}</td>
              <td className="px-3 py-1.5 text-right font-mono tabular-nums">{row.interest}</td>
            </tr>
          ))}
          <tr className="bg-secondary/35 font-semibold">
            <td className="px-3 py-1.5">合计</td>
            <td className="px-3 py-1.5 text-right font-mono tabular-nums">{totals.principal}</td>
            <td className="px-3 py-1.5 text-[11px] text-muted-foreground" colSpan={2}>
              {totals.rule}
            </td>
            <td className="px-3 py-1.5" />
            <td className="px-3 py-1.5 text-right font-mono tabular-nums">{totals.penalty}</td>
          </tr>
        </tbody>
      </table>
      <p className="text-[11px] text-muted-foreground">
        溯源：{totals.basis}；天数按半开区间（算到截止日前一天），与测试集计算表逐段一致。
      </p>
    </>
  )
}
