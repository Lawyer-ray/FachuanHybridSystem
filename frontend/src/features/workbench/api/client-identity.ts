import { clientApi } from './client'

/**
 * 证件识别（`POST /api/v1/client/identity-doc/recognize`）。
 *
 * Django admin 的「证件智能识别」用的就是这个端点（`identity_recognition_dialog.html`
 * + `identity_app_upload.js`）：传一张身份证 / 营业执照图片，后端 OCR + 规则（必要时
 * LLM）抽出姓名、证件号、地址、法定代表人等字段。编辑页把它接过来，新增自然人 /
 * 法人 / 非法人组织时不用再手打一遍——**律师手上通常就是一张照片**。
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

export interface RecognizeOptions {
  /** 默认 `auto`：让后端判型 */
  docType?: string
  signal?: AbortSignal
}

export async function recognizeIdentityDoc(
  file: Blob,
  opts: RecognizeOptions = {},
): Promise<IdentityRecognizeResult> {
  const form = new FormData()
  // 后端按 UploadedFile 取，文件名要有（类型判型会看后缀）
  form.append('file', file, file instanceof File ? file.name : 'paste.png')
  form.append('doc_type', opts.docType ?? 'auto')
  return clientApi
    .post('identity-doc/recognize', { body: form, signal: opts.signal, retry: 0 })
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
