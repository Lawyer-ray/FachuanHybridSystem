/**
 * 证据明细抽屉的表单基件 + 三性字段定义。
 *
 * 放 drawer/ 而不是 components/shared：Field / EnumSelect 只是原生控件的包壳，三性
 * 常量也只有这一个抽屉在填。等第二个调用方真的出现再提权到 shared——提前共享一份
 * 只有一处使用的抽象，改的时候还要顾着不存在的第二方。
 */
import { selectCls } from '../field-styles'

/** 字段壳：标签 + 控件 + 错误/说明（仓库没有 label/field 组件，照 BasicFieldsSection 的写法） */
export function Field({ label, hint, error, children }: { label: string; hint?: string; error?: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-[12px] font-[600] text-secondary-foreground">{label}</span>
      {children}
      {error ? (
        <span className="text-[11px] text-status-red">{error}</span>
      ) : hint ? (
        <span className="text-[11px] text-muted-foreground/80">{hint}</span>
      ) : null}
    </label>
  )
}

/** 原生下拉：`未填`(空串) + 枚举标签表（顺序即 labels 的插入顺序） */
export function EnumSelect<T extends string>({ value, labels, onChange }: {
  value: T | ''
  labels: Record<T, string>
  onChange: (value: T | '') => void
}) {
  return (
    <select className={selectCls} value={value} onChange={(e) => onChange(e.target.value as T | '')}>
      <option value="">未填</option>
      {Object.entries(labels).map(([option, label]) => (
        <option key={option} value={option}>{label as string}</option>
      ))}
    </select>
  )
}
