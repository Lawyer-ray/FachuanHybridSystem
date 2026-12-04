/**
 * 素材包 · 恒晟五金诉雅居家具买卖合同纠纷（法穿测试集（评委修改版）V2_20261204 · 02-诉讼线）。  // privacy-allow
 *
 * 数据全部取自测试集里的 5 个阶段目录，逐条可回溯：
 *   1-材料流入与拆分（45 页 → 15 类 33 份）、2-归案与起诉条件（12 项要素 + 利冲 0 命中）、
 *   3-文书起草（14 组证据 / 计算表 374,928.87）、4-盖章回传核对（6 处缺陷）、
 *   5-一张网立案（21 字段）。
 *
 * **换素材 = 新建一个同类型的对象**，场景代码不动。
 *
 * 分片（单文件 450 行硬红线）：`hs-yj/segments.ts` 页段表、`hs-yj/head.ts` 抬头与当事人、
 * `hs-yj/prep.ts` 1–3 站、`hs-yj/trial.ts` 4–5 站、`hs-yj/filing.ts` 6–7 站。
 */

import type { LitigationPack } from '../types'

import { HS_YJ_FILING } from './hs-yj/filing'
import { HS_YJ_HEAD } from './hs-yj/head'
import { HS_YJ_PREP } from './hs-yj/prep'
import { HS_YJ_TRIAL } from './hs-yj/trial'

export const HS_YJ_PACK: LitigationPack = {
  ...HS_YJ_HEAD,
  ...HS_YJ_PREP,
  ...HS_YJ_TRIAL,
  ...HS_YJ_FILING,
}
