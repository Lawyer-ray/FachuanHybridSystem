/**
 * 当事人 360 →「发补料上传链接」的状态机：**填表 → 出链接**，同一个对话框两阶段。
 *
 * 为什么单独一个 hook：对话框里同时有「表单四格 + 一次 POST + 成功后的明文链接展示」，
 * 请求编排（busy / error / 明文只在内存里留一次）和渲染混在一个函数里时，
 * 「关窗后明文是否还挂着」「连点会不会生成两条链接」这类问题读不出来。
 *
 * 两处硬约束落在本文件：
 * - `client_name` 固定等于当事人姓名：当事人页不该再让人手输一遍称呼（材料预处理页那份
 *   弹窗是通用弹窗，才需要自己填）。
 * - 明文链接只在这里存一份，关窗即丢：token 后端只回一次，界面不得二次取回。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { publicUpload } from '@/app/paths'
import { errMessage } from '@/lib/errors'

import { createPartyUploadLink, type CreatedUploadLink } from '../../api'

/** 默认标题：补料场景十次有九次就叫这个，预填好，只需要改个性化那几次 */
const DEFAULT_TITLE = '补交材料'

/** 默认 7 天：补料是一次性动作，链接不该长期挂在外面 */
const DEFAULT_EXPIRES_DAYS = 7

/** 有效期档位（只给这三档，不给手填任意天数——补料用不到一年期链接） */
export const EXPIRES_DAYS = [7, 30, 90] as const

export interface PartyUploadLinkForm {
  title: string
  note: string
  /** 关联项目（委托合同）id；null = 不关联 */
  contractId: number | null
  expiresDays: number
}

/** 创建成功后的展示态：明文 URL 与到期时间，只在这一层留一次 */
export interface PartyUploadLinkResult {
  url: string
  title: string
  expiresAt: string | null
}

function emptyForm(): PartyUploadLinkForm {
  return { title: DEFAULT_TITLE, note: '', contractId: null, expiresDays: DEFAULT_EXPIRES_DAYS }
}

/**
 * 组装可发出去的**完整**链接。
 *
 * 后端创建响应 `UploadLinkCreatedOut` 只有 `token`，**没有 `url` 字段**
 * （见 `src/types/api-schema.d.ts` 的 UploadLinkCreatedOut），所以链接必须前端拼：
 * `app/paths.ts` 的 `publicUpload(token)`（= ROUTES.clientUpload `/u/:token` 的实例形态）
 * 再补当前站点 origin —— 公网域名与内网 IP 各自成立，不写死 host。
 * `created.url` 目前拿不到，留着 `??` 是给「后端哪天真下发（可能是相对路径）」兜底：
 * `new URL(相对或绝对, origin)` 两种形态都吃得下。
 */
export function uploadLinkUrl(created: CreatedUploadLink): string {
  return new URL(created.url ?? publicUpload(created.token), window.location.origin).toString()
}

export function useUploadLink({ open, partyName }: { open: boolean; partyName: string }) {
  const [form, setForm] = useState<PartyUploadLinkForm>(emptyForm)
  const [busy, setBusy] = useState(false)
  /** 失败原因原样展示在表单里：静默失败会让律师以为链接已经发出去了 */
  const [error, setError] = useState('')
  const [created, setCreated] = useState<PartyUploadLinkResult | null>(null)
  /** 请求会话：每次重开弹窗 +1，晚到的旧请求只有回到自己那一次会话才能写 state */
  const sessionRef = useRef(0)
  /** 在途请求跨开关窗存活：重开时 busy 被复位也不能再发一次（两次 POST = 两条有效链接） */
  const inFlightRef = useRef(false)

  // 每次打开都归零：上一次敲的标题不该串进新链接，明文 token 更不该重新出现在屏上
  useEffect(() => {
    if (!open) return
    sessionRef.current += 1
    setForm(emptyForm())
    // 旧会话的 POST 还在飞：保持「生成中」，否则重开后能再点一次
    setBusy(inFlightRef.current)
    setError('')
    setCreated(null)
  }, [open])

  const patchForm = useCallback((patch: Partial<PartyUploadLinkForm>) => {
    setForm((f) => ({ ...f, ...patch }))
  }, [])

  const submit = useCallback(async () => {
    const title = form.title.trim()
    if (!title || busy || inFlightRef.current) return
    const session = sessionRef.current
    inFlightRef.current = true
    setBusy(true)
    setError('')
    try {
      const link = await createPartyUploadLink({
        title,
        client_name: partyName,
        // 空说明不下发，让后端走默认空串，免得上传页顶一条空白说明
        note: form.note.trim() || undefined,
        contract_id: form.contractId,
        expires_days: form.expiresDays,
      })
      // 旧会话的结果不许写进重开后的新表单（会把新会话状态盖掉）
      if (session === sessionRef.current) {
        setCreated({ url: uploadLinkUrl(link), title, expiresAt: link.expires_at ?? null })
      }
    } catch (e) {
      // 权限 / 过期 / 网络都在这里：errMessage 会优先取后端 message，取不到才用兜底文案
      if (session === sessionRef.current) setError(errMessage(e, '生成链接失败，请检查网络后重试'))
    } finally {
      inFlightRef.current = false
      setBusy(false)
    }
  }, [busy, form, partyName])

  return {
    form,
    patchForm,
    busy,
    error,
    created,
    submit,
    /** 标题是必填（后端 `UploadLinkCreateIn.title` 非空），空标题时提交键就该灰着 */
    canSubmit: form.title.trim() !== '' && !busy,
  }
}
