import { createApiClient } from './api'

/**
 * 证件识别（`POST /api/v1/client/identity-doc/recognize`）+ 识别结果 → 建档字段的映射。
 *
 * Django admin 的「证件智能识别」用的就是这个端点（`identity_recognition_dialog.html`
 * + `identity_app_upload.js`）：传一张身份证 / 营业执照图片，后端 OCR + 规则（必要时
 * LLM）抽出姓名、证件号、地址、法定代表人等字段。**律师手上通常就是一张照片**，
 * 所以凡是要手打一遍当事人档案的地方都该接这条链路。
 *
 * ═══ 为什么放在 `lib/` 而不是某个 feature ═══
 * 消费方是两个业务域：当事人库的建档弹窗（`features/party`）与办案工作台的新增当事人
 * 弹窗（`features/workbench/party-picker`）。留在任一 feature 里都会让另一个跨域深引
 * （`no-restricted-imports` 禁止），而两处各抄一份 `partyFromIdDoc` 正是「同一件事两种
 * 口径」的来源——营业执照的信用代码被写进「身份证号」那格就是这么来的。这里只放
 * **端点 + 纯映射**，没有 React、没有 UI，任何一层都能引。
 *
 * 口径：
 * - `doc_type` 传 `auto` 让后端判型（身份证 / 护照 / 营业执照 / 法人身份证…）；
 * - 不传 `model`：只走 OCR + 规则，够快；识别不出来时前端让人手填，不在这里兜底 LLM；
 * - 接口回 `success:false` 也是 200（识别失败是业务结果，不是 HTTP 错误），
 *   必须读 `error`，不能只看状态码。
 */
export interface IdentityRecognizeResult {
  success: boolean
  /** 判出来的证件类型：id_card / passport / business_license / legal_rep_id_card … */
  doc_type: string
  extracted_data: Record<string, string | null | undefined>
  confidence: number
  error?: string | null
  raw_text?: string
}

/** 前缀是单数 `client`、路径段是复数 `clients` —— 后端 router 就这么挂的，不是笔误 */
const clientApi = createApiClient({ prefix: '/api/v1/client' })

/**
 * 证件识别请求超时：**不能吃 ky 的 10s 默认值**（2026-12-01 实测踩坑）。
 *
 * 这条链路在后端的 OCR 路径由 `OCR_PROVIDER` 决定：macOS 下 `auto`/`mac_vision`
 * 优先 Apple Vision 本地识别；`paddleocr_api` 时走云端 Job（PaddleOCR-VL-1.6，
 * 「提交云端 Job → 轮询取结果」）。`logs/api.log` 里那次真实失败：
 * `16:54:41` 收到请求 → `16:54:46` job=pending → `16:55:58` job=done，**整条 77 秒**；
 * ky 默认 10s 一到就抛 `TimeoutError`，`errMessage` 把它翻成「请求超时，请稍后重试」——
 * 用户以为识别失败，其实后端还在跑、最后是成功的，结果被白扔（弹窗里字段一个都没填）。
 * 本地 OCR 兜底冷启动也要 20s 上下（模型加载），同样过不了 10s。
 *
 * 给 120s：覆盖实测最坏值并留余量。真要更久（云端排队）就中断并让人手填——
 * 识别只是**预填**，不是建档的必经路径，无限等下去比超时更糟。
 */
export const IDENTITY_RECOGNIZE_TIMEOUT_MS = 120_000

export interface RecognizeOptions {
  /** 默认 `auto`：让后端判型 */
  docType?: string
  signal?: AbortSignal
  /** 覆盖默认超时（单测与特殊入口用；正常调用请用 `IDENTITY_RECOGNIZE_TIMEOUT_MS`） */
  timeoutMs?: number
}

export async function recognizeIdentityDoc(
  file: Blob,
  opts: RecognizeOptions = {},
): Promise<IdentityRecognizeResult> {
  const form = new FormData()
  // 后端按 UploadedFile 取，文件名要有（类型判型会看后缀）
  form.append('file', file, file instanceof File ? file.name : 'paste.png')
  return clientApi
    .post('identity-doc/recognize', {
      body: form,
      // `doc_type` 是**查询参数**，不是表单字段：后端签名是 `doc_type: str = "auto"`
      // （Django Ninja 把非 File 参数一律当 query），admin 侧也是拼在 URL 上
      // （`?doc_type=`）。早先塞进 FormData 会被静默忽略，恒等于 auto。
      searchParams: { doc_type: opts.docType ?? 'auto' },
      timeout: opts.timeoutMs ?? IDENTITY_RECOGNIZE_TIMEOUT_MS,
      signal: opts.signal,
      retry: 0,
    })
    .json<IdentityRecognizeResult>()
}

/** 识别结果 → 新增当事人表单能用的字段（字段名与 Django admin 的填充逻辑同口径） */
export interface PartyFromIdDoc {
  clientType: 'natural' | 'legal' | null
  name: string
  idNumber: string
  legalRepresentative: string
  /** 法定代表人/负责人身份证号（只有「法定代表人身份证」这张证件能填） */
  legalRepresentativeIdNumber: string
  phone: string
  address: string
}

/** 识别结果里有没有能填进表单的值：`success` ≠ 「填得进去」（只剩到期日的证件也是 success） */
export function hasFillableField(result: IdentityRecognizeResult): boolean {
  const m = partyFromIdDoc(result)
  return Boolean(
    m.name || m.idNumber || m.legalRepresentative || m.legalRepresentativeIdNumber || m.phone || m.address,
  )
}

const pick = (data: Record<string, unknown>, ...keys: string[]): string => {
  for (const key of keys) {
    const value = data[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
}

/**
 * 映射规则对齐 admin（`identity_app_form.js` 的 `fillClientForm`）：
 * - 营业执照：公司名 → 名称、信用代码 → 证件号、法定代表人 → 法定代表人，类型记「法人」；
 * - 其它（身份证 / 护照 / 港澳通行证 / 居住证 / 户口本）：姓名 + 证件号，类型记「自然人」，
 *   其中「法定代表人身份证」只用来补法定代表人证件号，不该把当事人改成自然人 ——
 *   那种证件请走法人建档里的法定代表人字段。
 * - `clientType: null` = 这张证件不决定类型（例如法人身份证），调用方保留当前选择。
 */
export function partyFromIdDoc(result: IdentityRecognizeResult): PartyFromIdDoc {
  const data = result.extracted_data ?? {}
  const address = pick(data, 'address', '住所', '住址')
  const phone = pick(data, 'phone', 'phone_number', 'tel', 'mobile')

  if (result.doc_type === 'business_license') {
    return {
      clientType: 'legal',
      name: pick(data, 'company_name', 'name'),
      idNumber: pick(data, 'credit_code', 'id_number', 'unified_social_credit_code'),
      legalRepresentative: pick(data, 'legal_representative', 'legal_person', 'person_name'),
      legalRepresentativeIdNumber: '',
      phone,
      address,
    }
  }

  if (result.doc_type === 'legal_rep_id_card') {
    // 单独一张法人身份证只够补「法定代表人」和「法定代表人身份证号」这两格；
    // 他的身份证号不能写进法人的「证件号」（那里放统一社会信用代码），
    // 所以类型、名称、证件号一律不动。
    return {
      clientType: null,
      name: '',
      idNumber: '',
      legalRepresentative: pick(data, 'name'),
      legalRepresentativeIdNumber: pick(data, 'id_number', 'id_card_number'),
      phone: '',
      address: '',
    }
  }

  return {
    clientType: 'natural',
    name: pick(data, 'name'),
    idNumber: pick(data, 'id_number', 'id_card_number', 'passport_number', 'permit_number'),
    legalRepresentative: '',
    legalRepresentativeIdNumber: '',
    phone,
    address,
  }
}

/** 证件类型的中文名（识别结果 / 提示条共用一份，避免两个弹窗各写一张表） */
export const DOC_TYPE_LABEL: Record<string, string> = {
  id_card: '身份证',
  passport: '护照',
  hk_macao_permit: '港澳通行证',
  residence_permit: '居住证',
  household_register: '户口本',
  business_license: '营业执照',
  legal_rep_id_card: '法定代表人身份证',
}
