/**
 * 协作在场的最小成员形状（工作台文档卡、演示舞台共用）。
 *
 * `id` 允许字符串：真实律师是数字主键（`GET /doc-workspace/presence` 的 `user_id`），
 * 演示身份是 `zheng/wang/chen/somchai` 这类字符串，两边都要能塞进同一份头像条。
 * `role` 可选——后端名单里暂时没有它，别让展示层依赖一个取不到的字段。
 */
export interface CollabMember {
  id: number | string
  name: string
  role?: string
}
