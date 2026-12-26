import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { projectDetail } from '@/app/paths'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { errMessage } from '@/lib/errors'

import {
  addContractParty,
  createPartyClient,
  removeContractParty,
  updateContract,
  type ClientPrefill,
  type PartyClientHit,
} from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import type { ContractListItem, ContractUpdatePayload } from '../../types'
import { UnsavedChangesDialog } from '../deal-detail/UnsavedChangesDialog'
import { refetchContractAndCases } from '../deal-detail/refetch-contract'
import { humanizeConflictReason } from '../../conflict-domain'
import { useDocDirtyGuard } from '../deal-detail/use-doc-dirty-guard'
import { OaLoginDialog } from '../OaLoginDialog'
import { BasicFieldsSection } from './BasicFieldsSection'
import { FinanceFieldsSection } from './FinanceFieldsSection'
import { PartiesSection } from './PartiesSection'
import { usePartyConflicts } from './use-party-conflicts'
import {
  formFromContract,
  toUpdatePayload,
  validateForm,
  type FormErrors,
  type ProjectEditForm as FormModel,
} from './project-edit-form'

/**
 * 编辑表单本体（数据已到位后渲染，初值由父级的 `key` 收口）。
 *
 * 提交链路刻意做成「一次 PUT + 三件事」：
 * - **只发脏字段**（后端 `exclude_unset`：不传=不动，传 null=真清空）；
 * - 财务四字段出现就必须 `confirm_finance=true`，且后端要管理员——所以先弹一次
 *   确认，把「会记财务日志 / 需要管理员」讲在按钮之前；
 * - `status` 改「已归档」会把该项目下所有在办案件一起结案（不可逆），同样必须确认。
 *
 * **当事人是例外**：它走独立的 `POST/DELETE /contracts/{id}/parties`，点一下即生效，
 * 不参与这次 PUT（原因见 `api/party.ts` 与 `PartiesSection.tsx` 的注释）。
 */
export function ProjectEditForm({ contract }: { contract: ContractListItem }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [form, setForm] = useState<FormModel>(() => formFromContract(contract))
  const [errors, setErrors] = useState<FormErrors>({})
  const [saving, setSaving] = useState(false)
  /** 当事人区的请求在飞（增/删/改身份共用）：整块禁用，防连点出重复当事人 */
  const [partyBusy, setPartyBusy] = useState(false)
  /** 利冲因 OA 登录态失效而没查成 → 自动弹扫码登录窗（记下要重查的那个人） */
  const [oaLogin, setOaLogin] = useState<{ name: string; role: string } | null>(null)
  /** 本页只自动弹一次：扫完重查仍然失败时不该再弹，否则「弹窗→重查→弹窗」会打转 */
  const oaPrompted = useRef(false)
  /** 待确认的提交（财务改动 / 归档结案）：确认后才真的发请求 */
  const [pending, setPending] = useState<{
    payload: ContractUpdatePayload
    finance: boolean
    archive: boolean
  } | null>(null)

  const { payload, confirmFinance } = useMemo(() => toUpdatePayload(form, contract), [form, contract])
  const dirty = Object.keys(payload).length > 0
  const archiveNow = payload.status === 'archived' && contract.status !== 'archived'

  // 利冲预查：**只在新增当事人时查**（开页不查，理由见 use-party-conflicts 文件头）
  const { lookups: conflicts, retry: retryConflict, checkOne } = usePartyConflicts(contract.id)

  const doc = useDocDirtyGuard()
  const guardDirty = doc.guard
  const markDirty = doc.markDirty

  // 表单脏 → 同一套守卫（取消/返回时问一句）；关页签另走原生提示
  useEffect(() => {
    markDirty(dirty)
  }, [dirty, markDirty])
  useEffect(() => {
    if (!dirty) return
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [dirty])

  const onChange = useCallback((patch: Partial<FormModel>) => {
    setForm((prev) => ({ ...prev, ...patch }))
  }, [])

  /**
   * 当事人区的统一通道：置忙 → 调接口 → 回读这份合同 → toast。
   *
   * 回读走 `refetchContractAndCases`（详情页与编辑页同一个缓存键）：改完直接返回
   * 详情页看到的就是新当事人，不需要手动刷新。失败不吞：后端 403/404 的文案透出。
   */
  const runPartyAction = useCallback(
    async (action: () => Promise<unknown>, okText: string, after?: () => void) => {
      setPartyBusy(true)
      try {
        await action()
        refetchContractAndCases(qc, contract.id)
        toast.success(okText)
        // 挂成功之后才查利冲：失败时不应该再多打一次 OA，也不该弹利冲提示
        after?.()
      } catch (e) {
        toast.error(errMessage(e, '当事人保存失败'), { duration: 8000 })
      } finally {
        setPartyBusy(false)
      }
    },
    [qc, contract.id],
  )

  /**
   * 挂上之后立刻把利冲结论顶到眼前。
   *
   * 不做「查完再挂」：`checkConflicts` 走 OA，最坏 60 秒、失败还会降级成 unknown，
   * 把它当前置闸门等于让律师为一次参考性预查等一分钟（与新建项目页同一口径：
   * 预查只提示，不阻断）。命中风险时用对应档位的 toast 说明下一步。
   */
  const announceConflict = useCallback(
    (name: string, role: string) => {
      void checkOne(name, role)
        .then((result) => {
          if (result.verdict === 'block') {
            toast.error(`利冲预查：${result.advice}`, { duration: 12000 })
          } else if (result.verdict === 'approve' || result.verdict === 'review') {
            toast.warning(`利冲预查：${result.advice}`, { duration: 10000 })
          } else if (result.verdict === 'unknown') {
            // 降级原因里有异常码/类名，翻成人话再提示（见 conflict-domain 的同名函数）
            const why = humanizeConflictReason(result.degraded_reason)
            toast.warning(why ? `利冲没查成：${why}` : '利冲没查成，请到 OA 人工核对', { duration: 10000 })
            // 登录态失效是**唯一**有明确下一步的降级：直接把扫码登录窗弹出来，
            // 扫完自动重查这个人（其它降级原因不弹，免得让人莫名其妙看到一个登录窗）
            if (!oaPrompted.current && /登录态|扫码|Cookie/i.test(why)) {
              oaPrompted.current = true
              setOaLogin({ name, role })
            }
          }
        })
        .catch(() => {
          // 查询本身失败已在行上标成「没查成」，这里不再叠一层 toast
        })
    },
    [checkOne],
  )

  const addParty = useCallback(
    (hit: PartyClientHit, role: string) => {
      void runPartyAction(() => addContractParty(contract.id, hit.id, role), `已添加「${hit.name}」`, () =>
        announceConflict(hit.name, role),
      )
    },
    [runPartyAction, announceConflict, contract.id],
  )

  /** 查企业后建档：预填里的法定代表人/信用代码是「法人客户」建档的硬前置 */
  const addPartyFromCompany = useCallback(
    ({ prefill, existingClientId, companyName, role }: {
      prefill: ClientPrefill
      existingClientId: number | null
      companyName: string
      role: string
    }) => {
      void runPartyAction(async () => {
        let clientId = existingClientId
        if (clientId == null) {
          const created = await createPartyClient({
            name: prefill.name || companyName,
            clientType: 'legal',
            // 非「对方当事人」才算本所客户：后端会据此把「委托人」校正成「对方当事人」
            isOurClient: role !== 'OPPOSING',
            legalRepresentative: prefill.legal_representative,
            idNumber: prefill.id_number,
            address: prefill.address,
            phone: prefill.phone,
          })
          clientId = created.id
        }
        await addContractParty(contract.id, clientId, role)
      }, existingClientId == null ? `已建档并添加「${companyName}」` : `已添加「${companyName}」`, () =>
        announceConflict(companyName, role),
      )
    },
    [runPartyAction, announceConflict, contract.id],
  )

  /** 手动建档（企业接口查不到 / 自然人）：法人必须带法定代表人，否则后端 400 */
  const addManualParty = useCallback(
    ({
      name,
      clientType,
      legalRepresentative,
      legalRepresentativeIdNumber,
      idNumber,
      phone,
      address,
      role,
    }: {
      name: string
      clientType: 'natural' | 'legal' | 'non_legal_org'
      legalRepresentative?: string
      legalRepresentativeIdNumber?: string
      idNumber?: string
      phone?: string
      address?: string
      role: string
    }) => {
      const trimmed = name.trim()
      void runPartyAction(async () => {
        const created = await createPartyClient({
          name: trimmed,
          clientType,
          isOurClient: role !== 'OPPOSING',
          legalRepresentative,
          legalRepresentativeIdNumber,
          idNumber,
          phone,
          address,
        })
        await addContractParty(contract.id, created.id, role)
      }, `已建档并添加「${trimmed}」`, () => announceConflict(trimmed, role))
    },
    [runPartyAction, announceConflict, contract.id],
  )

  const removeParty = useCallback(
    (clientId: number) => {
      const name = contract.contract_parties.find((p) => p.client_id === clientId)?.client_detail?.name
      void runPartyAction(() => removeContractParty(contract.id, clientId), name ? `已移除「${name}」` : '已移除当事人')
    },
    [runPartyAction, contract],
  )

  /** 改身份 = 再 POST 一次同一条（后端是幂等 upsert，已挂过就只改 role） */
  const changePartyRole = useCallback(
    (clientId: number, role: string) => {
      const name = contract.contract_parties.find((p) => p.client_id === clientId)?.client_detail?.name
      // 身份变了 = 利冲立场变了：立刻按新身份重查，旧结论在查询中就被覆盖，不再贴在行上
      void runPartyAction(
        () => addContractParty(contract.id, clientId, role),
        '身份已更新',
        name ? () => announceConflict(name, role) : undefined,
      )
    },
    [runPartyAction, announceConflict, contract],
  )

  const back = useCallback(() => {
    guardDirty(() => void navigate(projectDetail(contract.id)))
  }, [guardDirty, navigate, contract.id])

  const doSave = async (body: ContractUpdatePayload, finance: boolean) => {
    setSaving(true)
    try {
      const updated = await updateContract(contract.id, body, { confirmFinance: finance })
      // 先落缓存：返回详情页立刻是新值，不用等一次往返
      qc.setQueryData(workbenchKeys.contract(contract.id), updated)
      // 状态/案型会影响左栏案件卡，统一走这组刷新（与详情页写操作同口径）
      refetchContractAndCases(qc, contract.id)
      toast.success('已保存')
      markDirty(false)
      void navigate(projectDetail(contract.id), { replace: true })
    } catch (e) {
      // 后端 400「关键财务操作需二次确认」/403「修改财务数据需要管理员权限」原样透出
      toast.error(errMessage(e, '保存失败'), { duration: 8000 })
    } finally {
      setSaving(false)
    }
  }

  const submit = () => {
    const found = validateForm(form)
    setErrors(found)
    if (Object.keys(found).length > 0) {
      toast.error('还有字段需要修正')
      return
    }
    if (!dirty) return
    if (confirmFinance || archiveNow) {
      setPending({ payload, finance: confirmFinance, archive: archiveNow })
      return
    }
    void doSave(payload, false)
  }

  return (
    <main className="app-page-enter mx-auto max-w-[820px] px-[30px] pt-[26px] pb-24 max-[680px]:px-3 max-[680px]:pt-4">
      {/* 面包屑：项目名吃掉剩余宽度并截断——以前 max-w-[360px] 在窄屏上挤成多行，
          尾部的「/ 编辑」被压成竖排单字并顶出容器 */}
      <nav className="mb-2 flex items-center gap-1.5 text-small text-muted-foreground">
        {/* 面包屑也是「离开」：有未保存改动时同样要拦一下，否则它成了守卫的漏口 */}
        <Link
          to="/projects"
          className="flex-none whitespace-nowrap hover:text-foreground"
          onClick={(e) => {
            e.preventDefault()
            guardDirty(() => void navigate('/projects'))
          }}
        >
          项目
        </Link>
        <span>/</span>
        <Link
          to={projectDetail(contract.id)}
          className="min-w-0 flex-1 truncate hover:text-foreground"
          onClick={(e) => {
            e.preventDefault()
            back()
          }}
        >
          {contract.name}
        </Link>
        <span className="flex-none">/</span>
        <span className="flex-none whitespace-nowrap text-secondary-foreground">编辑</span>
      </nav>

      <div className="mb-5 flex flex-wrap items-baseline gap-3">
        <h1 className="text-display leading-[1.4] font-[740] tracking-[-0.02em]">编辑项目</h1>
        <span className="text-small text-muted-foreground">
          只提交改动过的字段；没改的地方不会被覆盖
        </span>
      </div>

      <form
        className="flex flex-col gap-5 rounded-panel border border-border bg-card px-6 py-5 shadow-sm max-[680px]:px-4"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        <BasicFieldsSection form={form} errors={errors} onChange={onChange} />
        <PartiesSection
          parties={contract.contract_parties ?? []}
          busy={partyBusy}
          conflicts={conflicts}
          onAdd={addParty}
          onAddFromCompany={addPartyFromCompany}
          onAddManual={addManualParty}
          onRemove={removeParty}
          onRoleChange={changePartyRole}
          onRetryConflict={retryConflict}
        />
        <FinanceFieldsSection form={form} errors={errors} onChange={onChange} />

        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={!dirty || saving}>
            {saving && <Loader2 className="mr-1 size-3.5 animate-spin" />}
            保存
          </Button>
          <Button type="button" variant="outline" onClick={back} disabled={saving}>
            取消
          </Button>
          <span className="ml-auto text-meta text-muted-foreground/80">
            {dirty ? '有未保存的改动' : '没有改动'}
          </span>
        </div>
      </form>

      {/* 财务 / 归档的二次确认：把代价写在按钮之前，不做事后追认 */}
      <AlertDialog open={pending !== null} onOpenChange={(v) => !v && setPending(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {pending?.archive && pending?.finance
                ? '确认归档并修改收费？'
                : pending?.archive
                  ? '确认把项目归档？'
                  : '确认修改收费？'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {pending?.finance && '改动收费会记一条财务日志，且需要管理员权限（否则会被后端拒绝）。'}
              {pending?.archive &&
                '归档会把本项目下所有在办案件一起结案，而且改回「在办」不会自动重开。'}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>再看看</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (!pending) return
                const { payload: body, finance } = pending
                setPending(null)
                void doSave(body, finance)
              }}
            >
              确认保存
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <OaLoginDialog
        open={oaLogin != null}
        onClose={() => setOaLogin(null)}
        onSuccess={() => {
          const pending = oaLogin
          setOaLogin(null)
          if (pending) retryConflict(pending.name, pending.role)
        }}
      />

      <UnsavedChangesDialog
        open={doc.pending}
        onStay={doc.stay}
        onLeave={doc.leave}
        title="表单里还有没保存的改动"
        description="现在离开，刚才改的字段都不会保存。"
        stayLabel="继续编辑"
        leaveLabel="放弃改动"
      />
    </main>
  )
}
