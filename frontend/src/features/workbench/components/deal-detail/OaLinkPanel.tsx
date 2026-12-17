import { useState } from 'react'
import { Link2, Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { linkContractToOa } from '../../api'
import { ActionButton } from './ui'

/**
 * 「OA 里已经建好卷了，把案号同步过来」——**就地展开的一块**。
 *
 * ═══ 为什么不再是弹窗 ═══
 * 这个动作的入口在「办理」抽屉里（按需办理 → 同步 OA 案号）。弹窗版本会在抽屉上
 * 再压一个几乎同样宽（520 对 520）的窗口：底层抽屉被压暗、还挡着案号上下文，关掉
 * 哪一层都像丢了东西。现在它长在抽屉里那块按钮下面，抽屉不动，案号预填也还看得见。
 *
 * ═══ 这个入口解决的是**顺序不由系统定** ═══
 * 现实中律师常常先在 OA 把案立好（行政在 OA 建卷），回本系统只是补数据。这时
 * 合同上空着的 OA 案号不代表「没立案」，只是**没同步**——没有这个入口，界面只能
 * 一直显示「未建卷」，律师在自己系统里无路可走。
 *
 * ═══ 行为 ═══
 * 按案号查 OA → 唯一命中就写回合同三个字段（案号 / 详情链接 / 律所ID）；
 * **多命中不自动挑**（同案号可能有历史重复建卷，绑错要人工解绑），列出来让人选。
 * 写库后父组件刷新项目数据，里程碑立刻从「未建卷」变成「卷号 XXXX」。
 */
export function OaLinkPanel({
  contractId,
  defaultCaseNo,
  onLinked,
  onClose,
}: {
  contractId: number
  /** 合同上已有的案号（预填，省一次输入） */
  defaultCaseNo?: string | null
  onLinked: () => void
  /** 「收起」：回到抽屉里的按钮那一行 */
  onClose: () => void
}) {
  const [caseNo, setCaseNo] = useState(defaultCaseNo ?? '')
  const [busy, setBusy] = useState<string | null>(null)
  const [candidates, setCandidates] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)

  const submit = async (guid?: string) => {
    setBusy(guid ?? 'lookup')
    setError(null)
    // 重新按案号查之前先清掉上一次的多命中候选：否则 matched===0 早退时旧候选还会
    // 渲染且可点，点「用这个」会拿旧 guid 把合同绑到与当前案号无关的 OA 案件
    if (!guid) setCandidates([])
    try {
      const r = await linkContractToOa(contractId, guid ? { guid } : { caseNo: caseNo.trim() })
      if (r.matched === 0) {
        setError('OA 里没有找到这个案号对应的案件')
        return
      }
      if (r.matched > 1) {
        // 多命中：不猜，让律师选
        setCandidates(r.guids)
        return
      }
      toast.success(`已关联 OA 案件 ${r.case_number ?? ''}`, { duration: 5000 })
      setCandidates([])
      onLinked()
      onClose()
    } catch (e) {
      setError(errMessage(e, '关联失败'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="rounded-card border border-border bg-card p-3.5">
      <p className="flex items-center gap-2 text-small font-[600] text-secondary-foreground">
        <Link2 className="size-3.5 text-muted-foreground" aria-hidden />
        导入 OA 案号
      </p>
      <p className="mt-1 text-meta leading-[1.6] text-muted-foreground">
        在 OA 里已经建好卷了？按案号查一次，把案号、详情链接、律所ID 写回这份合同。
        <b className="text-foreground">不会新建案件</b>，只是把 OA 的事实同步过来。
      </p>

      <div className="mt-2.5 flex flex-col gap-2">
        <div className="flex gap-2">
          <Input
            value={caseNo}
            onChange={(e) => {
              setCaseNo(e.target.value)
              setCandidates([])
            }}
            placeholder="律所 OA 案号，例：20XXOA0001"
            className="h-9"
            onKeyDown={(e) => {
              if (e.key === 'Enter' && caseNo.trim()) void submit()
            }}
          />
          <ActionButton dark disabled={!caseNo.trim() || busy != null} onClick={() => void submit()}>
            {busy === 'lookup' ? <Loader2 className="mr-1 size-3 animate-spin" /> : null}
            查询并写回
          </ActionButton>
        </div>

        {error && <p className="text-meta leading-[1.6] text-status-yellow-fg">{error}</p>}

        {candidates.length > 1 && (
          <div className="rounded-card border border-border bg-secondary/30 p-2">
            <p className="mb-1.5 text-meta text-muted-foreground">
              这个案号在 OA 里命中 {candidates.length} 个案件，选一个（选错要人工解绑）：
            </p>
            <ul className="flex flex-col gap-1">
              {candidates.map((g) => (
                <li key={g} className="flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate text-meta text-secondary-foreground">{g}</code>
                  <ActionButton sm disabled={busy != null} onClick={() => void submit(g)}>
                    {busy === g ? <Loader2 className="mr-1 size-3 animate-spin" /> : null}
                    用这个
                  </ActionButton>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="flex justify-end">
          <ActionButton sm onClick={onClose}>
            收起
          </ActionButton>
        </div>
      </div>
    </section>
  )
}
