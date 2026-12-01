/** 素材包 · 1–3 站：材料流入与拆分、归案与起诉条件、文书起草（含证据清单）。 */

import type { LitigationPack } from '../../types'

import { segments } from './segments'

type Part = Pick<LitigationPack, 'prep' | 'project' | 'contract' | 'oa' | 'evidence'>

export const HS_YJ_PREP: Part = {
  prep: {
    sourceName: '客户提交材料（整包扫描件）V1_20261126.pdf',
    totalPages: 45,
    segments,
    types: [
      { type: '采购合同', count: 1, pages: 5 },
      { type: '采购订单', count: 1, pages: 3 },
      { type: '报价单', count: 1, pages: 1 },
      { type: '送货单', count: 6, pages: 6, note: '6 张，按单号区分' },
      { type: '出库单', count: 1, pages: 2 },
      { type: '物流签收', count: 1, pages: 3 },
      { type: '对账单', count: 3, pages: 3 },
      { type: '发票', count: 3, pages: 3 },
      { type: '收款回单', count: 1, pages: 2 },
      { type: '微信记录', count: 8, pages: 8, note: '连续 8 页，属同一份材料' },
      { type: '质量异议函', count: 1, pages: 1 },
      { type: '折让协议', count: 1, pages: 2 },
      { type: '催款函', count: 1, pages: 1 },
      { type: '律师函', count: 1, pages: 2 },
      { type: '当事人主体信息', count: 3, pages: 3 },
    ],
    review: [
      {
        id: 'dis-33-06',
        kind: 'disagreement',
        severity: 'high',
        title: '第 33 页第 6 行：两个引擎读得不一样',
        page: 33,
        detail: 'MinerU「一共386,000」／PaddleOCR-VL「一共368,000」',
        action: '采用某一侧，或手改',
      },
      {
        id: 'dis-31-08',
        kind: 'disagreement',
        severity: 'medium',
        title: '第 31 页第 8 行：金额个位不一致',
        page: 31,
        detail: 'MinerU「26,928.87」／PaddleOCR-VL「2,6928.87」',
        action: '采用某一侧',
      },
      {
        id: 'qual-44',
        kind: 'quality',
        severity: 'medium',
        title: '第 44 页：证件缺字段（身份证有效期未取到）',
        page: 44,
        detail: '版面中有效期区域被印章遮盖，OCR 置信度 0.41',
        action: '补录或框选取字',
      },
      {
        id: 'seg-19',
        kind: 'segment',
        severity: 'low',
        title: '第 19 页：切分点按版面标题推断',
        page: 19,
        detail: '物流运单与签收凭证之间无显式标题，按页眉推断',
        action: '确认切分',
      },
    ],
    engine: {
      page: 33,
      title: '微信聊天记录（第 5 部分）',
      lines: [
        { line: 6, a: '对账单发您邮箱了，三个结算期一共386,000。', b: '对账单发您邮箱了，三个结算期一共368,000。', same: false },  // privacy-allow
        { line: 10, a: '发票我20号已经开了，三张，您让财务认证一下。', b: '发票我20号已经开了，三张，您让财务认证一下。', same: true },  // privacy-allow
        { line: 22, a: '第二期也到期了，何总这边一共386,000了。', b: '第二期也到期了，何总这边一共386,000了。', same: true },  // privacy-allow
        { line: 26, a: '何总，收到3万了，谢谢。剩下的什么时候？', b: '何总，收到3万了，谢谢。剩下的什么时候？', same: true },  // privacy-allow
      ],
    },
    stages: ['正在识别文字 45/45 页', '双引擎交叉比对：MinerU × PaddleOCR-VL', '正在智能分段', '收尾中'],
  },

  project: {
    elements: [
      { field: '案件名称', value: '恒晟五金诉雅居家具买卖合同纠纷', source: '采购合同' },  // privacy-allow
      { field: '案由', value: '买卖合同纠纷', source: '采购合同 + 送货单' },
      { field: '原告', value: '广州恒晟五金制品有限公司', source: '采购合同、营业执照' },  // privacy-allow
      { field: '被告', value: '佛山市顺德区雅居家具制造有限公司', source: '采购合同、企业信用信息' },  // privacy-allow
      { field: '合同编号', value: 'HS-YJ-2025-0063', source: '采购合同' },
      { field: '合同签订日', value: '2025-06-12', source: '采购合同' },
      { field: '合同金额', value: '500,000.00 元', source: '采购合同' },
      { field: '结算方式', value: '月结 60 天，次月 15 日前付款', source: '采购合同' },
      { field: '争议标的（暂计）', value: '374,928.87 元', source: '送货单 + 对账单 + 计算' },
      { field: '管辖法院', value: '广州市黄埔区人民法院', source: '采购合同第八条' },
      { field: '联系电话', value: '020-3298****', source: '送达地址确认书' },
      { field: '卷宗目录', value: '3-一审/1-立案材料（1-起诉状 … 9-其他）', source: '卷宗规范' },
    ],
    fee: { mode: '半风险', fixed: 18_000, ratio: 0.1, note: '前期固定费 + 按实收款项 10% 计收；诉讼费、保全费由甲方另行承担' },
    conflict: {
      verdict: 'none',
      hits: [],
      basis: '比对律所 OA 当事人库与本所在办案件库，命中 0 条',
    },
    dupCheck: '系统内无与企业名称、合同编号相符的案件',
  },

  contract: {
    title: '民事委托代理合同',
    clauses: [
      { no: '第一条', title: '委托事项', text: '甲方因与佛山市顺德区雅居家具制造有限公司买卖合同纠纷一案，委托乙方代理一审程序。' },  // privacy-allow
      {
        no: '第二条',
        title: '律师费',
        text: '2.1 本合同采用半风险收费：前期律师费人民币 18,000 元，于本合同签订后 5 个工作日内支付。',
        highlight: true,
      },
      {
        no: '第二条',
        title: '律师费（续）',
        text: '2.2 风险代理部分按甲方实际收到款项的 10% 计收，于每笔款项到账后 10 日内支付；前期费与风险部分不重叠。',
        highlight: true,
      },
      {
        no: '第二条',
        title: '律师费（续）',
        text: '2.3 诉讼费、保全费、保全保险费、公告费、差旅费等由甲方另行承担或先行垫付。',
        highlight: true,
      },
      { no: '第六条', title: '其他', text: '本合同一式两份，甲乙双方各执一份，自双方签章之日起生效。' },
    ],
  },

  oa: {
    site: '金诚同达OA',  // privacy-allow
    stages: [
      { label: '项目类型', value: '03 民商事' },
      { label: '案件阶段', value: '0301 一审' },
      { label: '代理何方', value: '01 原告' },
      { label: '业务种类', value: '030101 民商事诉讼' },
      { label: '收案日期', value: '2026-11-27' },
      { label: '加急', value: '否' },
    ],
    log: [
      { stage: '登录', message: '使用主办律师本人凭证登录 OA', ms: 2_140, ok: true },
      { stage: '校验', message: '合同归属与案件归属校验通过', ms: 180, ok: true },
      { stage: '建卷', message: '创建项目：03 民商事 / 0301 一审', ms: 1_460, ok: true },
      { stage: '建卷', message: '写入当事人：原告 1 名、被告 1 名', ms: 620, ok: true },
      { stage: '建卷', message: '写入代理律师：主办 1 名', ms: 410, ok: true },
      { stage: '利冲', message: '打开利冲检索页并检索当事人名称', ms: 2_880, ok: true },
      { stage: '利冲', message: '利冲结论：无冲突（0 命中）', ms: 300, ok: true },
      { stage: '立案', message: '提交立项申请', ms: 1_120, ok: true },
      { stage: '审核', message: '等待所内审核通过', ms: 6_400, ok: true },
      { stage: '回填', message: '审核通过，取回 OA 案号', ms: 540, ok: true },
      { stage: '回填', message: '写回合同：law_firm_oa_case_number / url / guid', ms: 210, ok: true },
      { stage: '完成', message: '会话结束（全程 16.2s）', ms: 90, ok: true },
    ],
    caseNumber: 'OA-2026-0418',
    backfillAt: '次日 08:30 · 定时任务',
  },

  evidence: {
    total: '以上证据共 14 组、45 页，随起诉状一并提交。',
    items: [
      { no: 1, name: '《五金配件采购合同》', type: '书证', pages: 5, purpose: '买卖合同关系；约定月结 60 天、日 0.05% 违约金', pageStart: 1, pageEnd: 5 },
      { no: 2, name: '供应商报价单', type: '书证', pages: 1, purpose: '各品类单价，与发票、对账单价格一致', pageStart: 9, pageEnd: 9 },
      { no: 3, name: '采购订单（3 份）', type: '书证', pages: 3, purpose: '被告分三次下单，确认数量与交期', pageStart: 6, pageEnd: 8 },
      { no: 4, name: '送货单（6 张）', type: '书证', pages: 6, purpose: '原告分 6 次送货、被告签收，货款合计 386,000.00 元', pageStart: 10, pageEnd: 15 },
      { no: 5, name: '出库单（汇总）', type: '书证', pages: 2, purpose: '与送货单一一对应的内部仓储记录', pageStart: 16, pageEnd: 17 },
      { no: 6, name: '物流运单及签收凭证', type: '书证', pages: 3, purpose: '6 次送货均由被告签收，从未拒收', pageStart: 18, pageEnd: 20 },
      { no: 7, name: '往来对账单（3 期）', type: '书证', pages: 3, purpose: '各结算期货款金额与到期日；被告未回签亦未异议，依合同视为确认', pageStart: 21, pageEnd: 23 },
      { no: 8, name: '增值税专用发票（3 张）', type: '书证', pages: 3, purpose: '已开票价税合计 386,000.00 元，被告已认证抵扣', pageStart: 24, pageEnd: 26 },
      { no: 9, name: '微信聊天记录（102 条）', type: '电子数据', pages: 8, purpose: '① 确认送货与对账；② 被告承认欠款并多次承诺付款；③ 质量异议协商过程；④ 原告持续催告（时效中断）', pageStart: 29, pageEnd: 36 },
      { no: 10, name: '银行收款回单', type: '书证', pages: 2, purpose: '被告 2026-06-28 支付 30,000.00 元，其余未付', pageStart: 27, pageEnd: 28 },
      { no: 11, name: '质量异议函（被告出具）', type: '书证', pages: 1, purpose: '被告提出质量异议的时间与范围', pageStart: 37, pageEnd: 37 },
      { no: 12, name: '质量折让协议', type: '书证', pages: 2, purpose: '双方就质量异议达成折让 8,000.00 元的合意，且被告承诺不再另行主张', pageStart: 38, pageEnd: 39 },
      { no: 13, name: '货款催收函、律师函及邮寄凭证', type: '书证', pages: 3, purpose: '原告已正式催告，被告仍不履行', pageStart: 40, pageEnd: 42 },
      { no: 14, name: '原告营业执照、法定代表人身份证明、被告企业信用信息', type: '书证', pages: 3, purpose: '双方主体资格及被告登记状态', pageStart: 43, pageEnd: 45 },
    ],
    anchors: [
      // 逐行原文＝真实 PDF 第 33 页的全部 32 行（发音人单独占行，与印刷一致）。
      // 行号是 1 起的绝对页内行号，`context[i]` 必须是第 i+1 行——所以这里不摘片段。
      {
        itemNo: 9,
        page: 33,
        line: 6,
        quote: '对账单发您邮箱了，三个结算期一共386,000。',  // privacy-allow
        context: [
          '微信聊天记录（第 5 部分）',
          '微信聊天记录（第 5 部分 / 共 8 部分）',
          '导出方式：微信「聊天记录迁移」→ 打印　　对话双方：恒晟·梁淑贞／雅居·何锦荣、李桂英',  // privacy-allow
          '─────────────────────────────────────────────',
          '[2026-05-22 10:15] 恒晟·梁淑贞：',  // privacy-allow
          '对账单发您邮箱了，三个结算期一共386,000。',  // privacy-allow
          '[2026-05-22 11:30] 雅居·何锦荣：',  // privacy-allow
          '好。',
          '[2026-05-22 11:32] 恒晟·梁淑贞：',  // privacy-allow
          '发票我20号已经开了，三张，您让财务认证一下。',  // privacy-allow
          '[2026-05-22 11:40] 雅居·何锦荣：',  // privacy-allow
          '知道了。',
          '[2026-06-05 09:20] 恒晟·梁淑贞：',  // privacy-allow
          '何总，第一期5月15号就该结了，麻烦安排一下。',  // privacy-allow
          '[2026-06-05 14:12] 雅居·何锦荣：',  // privacy-allow
          '最近下游回款慢，我催催财务。',
          '[2026-06-12 10:00] 恒晟·梁淑贞：',  // privacy-allow
          '何总，第二期这个月15号也到期了。',  // privacy-allow
          '[2026-06-12 10:20] 雅居·何锦荣：',  // privacy-allow
          '知道。',
          '[2026-06-20 10:05] 恒晟·梁淑贞：',  // privacy-allow
          '第二期也到期了，何总这边一共386,000了。',  // privacy-allow
          '[2026-06-20 15:22] 雅居·何锦荣：',  // privacy-allow
          '知道了，这个月先给3万，剩下的下个月。',
          '[2026-06-28 11:08] 恒晟·梁淑贞：',  // privacy-allow
          '何总，收到3万了，谢谢。剩下的什么时候？',  // privacy-allow
          '[2026-06-28 11:20] 雅居·何锦荣：',  // privacy-allow
          '下个月中旬。',
          '[2026-07-05 09:15] 恒晟·梁淑贞：',  // privacy-allow
          '何总，15号了，说好的款没到。',  // privacy-allow
          '─────────────────────────────────────────────',
          '（本页为第 5 部分，共 13 条；原始载体：梁淑贞手机，已备份）',  // privacy-allow
        ],
      },
      {
        itemNo: 4,
        page: 14,
        line: 6,
        quote: '收货单位：佛山市顺德区雅居家具制造有限公司（签收）',  // privacy-allow
        context: [
          '广州恒晟五金制品有限公司',  // privacy-allow
          '送　货　单',
          '客户名称：佛山市顺德区雅居家具制造有限公司',  // privacy-allow
          '送货日期：2026-05-06　　单号：SH-2026-0506-01',
          '',
          '收货单位：佛山市顺德区雅居家具制造有限公司（签收）',  // privacy-allow
          '签收人：李桂英　　签收日期：2026-05-07',
        ],
      },
    ],
  },

}
