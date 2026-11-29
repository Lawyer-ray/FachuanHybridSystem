/**
 * 发送消息的幂等键：**一次用户操作一个**，同一次发送的重试必须复用同一个。
 *
 * 后端拿它写进 `AgentMessage(session, role, idempotency_key)` 的唯一约束里：同键
 * 第二次到达时不再建轮、不再跑后端，只回一条 `duplicate_message`。于是这个键的
 * 唯一性直接决定「会不会把律师的两句话合并成一句」——
 *
 * - 必须是**跨标签页/跨设备**唯一的：本地自增（`local-1`）在第二个标签页里会从
 *   1 重新数，撞上就是「我在 B 页问的话被判成重复，什么都没发生」；
 * - 必须**只在用户真的发了一次**时换新：把重试也算成新操作的话，网络抖一下
 *   重发就会真的多跑一轮（正是幂等键要防的事）。
 *
 * 所以取 UUID，且由调用方（`store.send`）在**动作开始时**生成一次、沿发送链路
 * 一路传下去（`openMessageStream` 的请求体）。
 */

/**
 * 生成一个新键。
 *
 * `crypto.randomUUID` 已是基线（Safari 15.4+），但它是 **secure context 限定**的：
 * 真机 Safari 用局域网 `http://192.168.x.x:5090` 打开时它**不存在**（`crypto` 在，
 * `randomUUID` 是 undefined）。直接调会抛 TypeError 把发送整条链路打断，所以留一条
 * 手拼回退：时间戳 + 两段随机，36 进制的长度远超碰撞概率需要，也远低于后端 64 字符
 * 的长度上限（超上限后端会把它归一成空串 = 不去重，等于白做）。
 */
export function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const rand = () => Math.random().toString(36).slice(2, 10)
  return `${Date.now().toString(36)}-${rand()}-${rand()}`
}
