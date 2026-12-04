/**
 * 证件识别（`POST /api/v1/client/identity-doc/recognize`）在工作台桶出口里的再出口。
 *
 * 实现已下沉到 `lib/identity-doc.ts`：当事人库的建档弹窗（`features/party`）也要这条
 * 链路，留在任一 feature 里都会逼另一个域跨域深引，或者各抄一份 `partyFromIdDoc`
 * （「营业执照的信用代码写进身份证号那格」就是这么来的）。这里保留同名再出口，是为了
 * 不搬动工作台的桶出口（`api/index.ts` 的 `export * from './client-identity'`）与既有
 * 的 `vi.mock('../../api')` 边界——`IdentityDocDrop` / `NewClientPanel` 继续 `from '../../api'`。
 */
export * from '@/lib/identity-doc'
