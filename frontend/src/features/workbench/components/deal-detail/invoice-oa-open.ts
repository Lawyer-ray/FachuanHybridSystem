/**
 * 兼容出口：实现已上提到 `src/lib/invoice-oa-open.ts`。
 *
 * 上提原因见那边的文件头：首页「待认领发票」行的「去开票」也要走同一条链路，
 * 而它在别的 feature 里，不能深引本域内部文件、更不能复制一份端点调用。
 *
 * 本文件只为不惊动 `ProjectOaGroup` / `RailFees` 已有的 import 路径而保留，
 * 不要再往这里加逻辑（加在这儿的代码，lib 那份看不到）。
 */
export { openInvoiceRequest, resolveOaGuid } from '@/lib/invoice-oa-open'
export type { InvoiceOaOpened } from '@/lib/invoice-oa-open'
