/**
 * 归案建档的主体类型判定：只能按名称二分「个人 / 机构」。
 *
 * 这条链路拿到的只是草稿里识别出的自由文本当事人名，没有证照 / 统一社会信用代码可验；
 * 而 `legal` 要求非空法定代表人（后端 `ClientMutationService` 缺法代直接 400
 * `MISSING_LEGAL_REPRESENTATIVE` → 该当事人建不出来、进不了案件），所以机构只能判到
 * `non_legal_org`：下游文书与立案对 `legal` / `non_legal_org` 同口径按机构渲染，
 * 法定代表人留空由律师在当事人库补录后改判 `legal`。
 */

/** 机构主体的通名：归案没有证照可验，认「公司 / 银行 / 商行 / 合作社 …」这类机构后缀 */
const ORG_NAME_PATTERN =
  /公司|集团|企业|银行|支行|分行|商行|合作社|律所|事务所|中心|研究院|研究所|学校|学院|医院|协会|基金会|委员会|政府/

/** 当事人名是不是机构主体：含机构通名，或长到个人姓名装不下 */
export function looksLikeOrg(name: string): boolean {
  return name.length > 12 || ORG_NAME_PATTERN.test(name)
}
