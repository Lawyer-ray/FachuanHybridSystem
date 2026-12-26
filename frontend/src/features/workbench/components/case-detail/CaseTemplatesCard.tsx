import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { FileDown, Loader2, Plus, X } from 'lucide-react'
import { toast } from 'sonner'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { errMessage } from '@/lib/errors'

import {
  bindCaseTemplate,
  generateCaseTemplateDoc,
  listAvailableCaseTemplates,
  listCaseTemplateBindings,
  unbindCaseTemplate,
} from '../../api'
import type { CaseListItem } from '../../types'
import { SectionCard } from './SectionCard'

/**
 * 案件独立页「文书模板」卡：本案已绑定模板（可一键生成 docx 下载）+ 可绑定的模板库。
 *
 * 后端 `cases/template_binding_api.py` 早已提供绑定/解绑/生成三组端点（含按当事人
 * 生成授权委托书 / 法定代表人身份证明书），但此前前端从未接——律师只能回项目页走
 * 「生成文书」流水线。这里把「案件级模板文书」做成独立页的一块：绑定关系跟着案件走，
 * 生成即按案件当事人 + 法院 + 案号套模板下载。
 */
export function CaseTemplatesCard({ caseId, raw }: { caseId: number; raw: CaseListItem }) {
  const [picking, setPicking] = useState(false)
  const bindingsQ = useQuery({
    queryKey: ['workbench', 'case-templates', caseId],
    queryFn: () => listCaseTemplateBindings(caseId),
    staleTime: 60_000,
  })
  const availableQ = useQuery({
    queryKey: ['workbench', 'case-templates-available', caseId],
    queryFn: () => listAvailableCaseTemplates(caseId),
    enabled: picking,
    staleTime: 60_000,
  })

  const generate = useMutation({
    mutationFn: (templateId: number) => generateCaseTemplateDoc(caseId, { templateId }),
    onSuccess: () => toast.success('文书已生成并开始下载'),
    onError: (e) => toast.error(errMessage(e, '生成文书失败')),
  })
  const bind = useMutation({
    mutationFn: (templateId: number) => bindCaseTemplate(caseId, templateId),
    onSuccess: () => {
      toast.success('已绑定模板')
      setPicking(false)
      void bindingsQ.refetch()
      void availableQ.refetch()
    },
    onError: (e) => toast.error(errMessage(e, '绑定模板失败')),
  })
  const unbind = useMutation({
    mutationFn: (bindingId: number) => unbindCaseTemplate(caseId, bindingId),
    onSuccess: () => {
      toast.success('已解绑模板')
      void bindingsQ.refetch()
      void availableQ.refetch()
    },
    onError: (e) => toast.error(errMessage(e, '解绑模板失败')),
  })

  const categories = bindingsQ.data?.categories ?? []
  const total = bindingsQ.data?.total_count ?? 0
  const available = availableQ.data ?? []
  const hasParties = (raw.parties ?? []).length > 0

  return (
    <SectionCard
      title={`案件文书模板 · ${total}`}
      action={
        <button
          type="button"
          onClick={() => setPicking((v) => !v)}
          className="flex items-center gap-1 text-meta text-muted-foreground transition-colors hover:text-foreground"
        >
          {picking ? <X className="size-3" aria-hidden /> : <Plus className="size-3" aria-hidden />}
          {picking ? '取消' : '绑定模板'}
        </button>
      }
    >
      {bindingsQ.isPending ? (
        <LoadingBlock size="sm" text="正在读取模板绑定…" className="justify-start py-2" />
      ) : bindingsQ.isError ? (
        <div className="text-small text-muted-foreground">
          模板绑定读取失败：{errMessage(bindingsQ.error, '请稍后重试')}
          <button type="button" className="ml-2 underline" onClick={() => void bindingsQ.refetch()}>
            重试
          </button>
        </div>
      ) : categories.length === 0 ? (
        <p className="text-small text-muted-foreground/70">
          本案还没有绑定文书模板。点右上角「绑定模板」从模板库挑，绑定后一键生成 Word。
        </p>
      ) : (
        <div className="space-y-3">
          {categories.map((cat) => (
            <div key={cat.category}>
              <div className="mb-1 text-micro font-[650] tracking-[0.05em] text-muted-foreground/80">
                {cat.category_display}
              </div>
              <ul className="space-y-1">
                {cat.templates.map((t) => (
                  <li key={`${cat.category}-${t.template_id}-${t.binding_id ?? 'auto'}`} className="flex flex-wrap items-center gap-2 text-small">
                    <span className="min-w-[120px] flex-1 truncate font-[550] text-secondary-foreground" title={t.description}>
                      {t.name}
                    </span>
                    <StatusBadge tone="neutral" size="xs">
                      {t.binding_source_display}
                    </StatusBadge>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      disabled={generate.isPending}
                      onClick={() => generate.mutate(t.template_id)}
                    >
                      {generate.isPending ? (
                        <Loader2 className="size-3 animate-spin" aria-hidden />
                      ) : (
                        <FileDown className="size-3" aria-hidden />
                      )}
                      生成
                    </Button>
                    {t.binding_id != null && (
                      <button
                        type="button"
                        disabled={unbind.isPending}
                        onClick={() => unbind.mutate(t.binding_id as number)}
                        className="text-meta text-muted-foreground/70 transition-colors hover:text-status-red-fg disabled:opacity-50"
                      >
                        解绑
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}

      {!hasParties && total > 0 && (
        <p className="mt-2 text-micro leading-[1.55] text-status-yellow-fg">
          本案还没有当事人，需要当事人信息的模板（授权委托书 / 法定代表人身份证明书）生成会失败——先在概览里补齐当事人。
        </p>
      )}

      {picking && (
        <div className="mt-3 rounded-card border border-border-light bg-secondary/30 px-3 py-2">
          {availableQ.isPending ? (
            <LoadingBlock size="sm" text="正在读取可绑定模板…" className="justify-start py-1" />
          ) : availableQ.isError ? (
            <div className="text-small text-muted-foreground">
              可绑定模板读取失败：{errMessage(availableQ.error, '请稍后重试')}
            </div>
          ) : available.length === 0 ? (
            <p className="text-small text-muted-foreground/70">模板库里的活跃模板都已绑定，没有新的可绑。</p>
          ) : (
            <ul className="space-y-1">
              {available.map((t) => (
                <li key={t.template_id} className="flex flex-wrap items-center gap-2 text-small">
                  <span className="min-w-[120px] flex-1 truncate">{t.name}</span>
                  {t.case_sub_type_display && (
                    <span className="text-meta text-muted-foreground">{t.case_sub_type_display}</span>
                  )}
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    className="flex-none"
                    disabled={bind.isPending}
                    onClick={() => bind.mutate(t.template_id)}
                  >
                    绑定
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </SectionCard>
  )
}
