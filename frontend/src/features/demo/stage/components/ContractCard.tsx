import { FileText, Loader2, Save } from 'lucide-react'
import type { ReactNode } from 'react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { cn } from '@/lib/utils'

import { DEMO_TARGETS } from '../../types'

/**
 * 合同卡：卡头（文件名 / 状态 chip / 保存）+ 画布区。
 *
 * 画布是 children（真实 OnlyOffice 的挂载点），卡片不关心编辑器怎么加载；
 * 保存按钮只把点击交给 onSave——能不能真回写由舞台决定，这里不假装成功。
 * 保存中转圈并禁用，是给「关闭触发 status=2」那段等待一个可见交代。
 */
export function ContractCard({
  fileName,
  status,
  saving,
  onSave,
  children,
}: {
  fileName: string
  /** 画布此刻的状态文案（客户来稿 / 已保存 V2 …） */
  status: string
  saving: boolean
  onSave: () => void
  /** 编辑器画布（真实 onlyoffice / 离线回放图） */
  children: ReactNode
}) {
  return (
    <section
      data-demo={DEMO_TARGETS.contractCard}
      className="flex h-full min-h-0 flex-col overflow-hidden rounded-[12px] border border-border bg-card shadow-sm"
    >
      <div className="flex flex-none items-center gap-2 border-b border-border-light px-[13px] py-2">
        <FileText className="size-3.5 flex-none text-muted-foreground/70" aria-hidden />
        <span className="min-w-0 truncate text-[12.5px] font-semibold">{fileName}</span>
        <StatusBadge tone="neutral" className="ml-0.5">
          {status}
        </StatusBadge>
        <button
          type="button"
          data-demo={DEMO_TARGETS.saveBtn}
          onClick={onSave}
          disabled={saving}
          title="保存并回写演示合同"
          className={cn(
            'ml-auto inline-flex h-[27px] flex-none items-center gap-1 rounded-[7px] border px-2.5 text-[11.5px] font-semibold transition-all',
            saving
              ? 'cursor-not-allowed border-border bg-secondary/50 text-muted-foreground/55'
              : 'border-foreground bg-foreground text-background hover:opacity-85',
          )}
        >
          {saving ? <Loader2 className="size-3 animate-spin" aria-hidden /> : <Save className="size-3" aria-hidden />}
          {saving ? '保存中…' : '保存'}
        </button>
      </div>
      <div className="min-h-0 flex-1 bg-background">{children}</div>
    </section>
  )
}
