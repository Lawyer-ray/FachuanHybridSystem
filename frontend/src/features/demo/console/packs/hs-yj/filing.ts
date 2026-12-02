/** 素材包 · 6–7 站：一张网立案、送达与归档（含立案 21 字段）。 */

import type { LitigationPack } from '../../types'

type Part = Pick<LitigationPack, 'courtFiling' | 'delivery' | 'archive'>

export const HS_YJ_FILING: Part = {
  courtFiling: {
    fields: [
      { label: '案件类型', value: '民事一审', source: '起诉状标题' },
      { label: '案由', value: '买卖合同纠纷', source: '起诉状「案由」' },
      { label: '受理法院', value: '广州市黄埔区人民法院', source: '合同第八条' },
      { label: '审判程序', value: '简易程序', source: '标的额 < 500 万元' },
      { label: '原告名称', value: '广州恒晟五金制品有限公司', source: '营业执照' },  // privacy-allow
      { label: '原告证件类型', value: '统一社会信用代码', source: '营业执照' },
      { label: '原告证件号码', value: '91440101MA7K2P9D3F', source: '营业执照' },
      { label: '原告法定代表人', value: '邓志强', source: '法定代表人身份证明书' },
      { label: '原告联系电话', value: '020-3298****', source: '送达地址确认书' },
      { label: '被告名称', value: '佛山市顺德区雅居家具制造有限公司', source: '企业信用信息' },  // privacy-allow
      { label: '被告证件类型', value: '统一社会信用代码', source: '公示信息打印件' },
      { label: '被告证件号码', value: '91440606MA4L6T2B8N', source: '公示信息打印件' },
      { label: '被告法定代表人', value: '何锦荣', source: '公示信息打印件' },
      { label: '被告住所地', value: '佛山市顺德区乐从镇罗沙工业区兴业三路11号', source: '公示信息打印件' },
      { label: '诉讼请求金额', value: '374,928.87', source: '计算表' },
      { label: '其中：货款', value: '348,000.00', source: '对账单' },
      { label: '其中：违约金', value: '26,928.87', source: '计算表' },
      { label: '案件受理费', value: '6,923.93', source: '诉讼费用交纳办法第13条' },
      { label: '是否申请保全', value: '是', source: '财产保全申请书' },
      { label: '送达地址', value: '广州市黄埔区永和街新业路26号', source: '送达地址确认书' },
      { label: '代理律师', value: '黄崧', source: '授权委托书' },  // privacy-allow
    ],
    amounts: [
      { item: '标的金额', complaint: '374,928.87', form: '374,928.87', sheet: '374,928.87', ok: true },
      { item: '货款本金', complaint: '348,000.00', form: '348,000.00', sheet: '348,000.00', ok: true },
      { item: '违约金', complaint: '26,928.87', form: '26,928.87', sheet: '26,928.87', ok: true },
      { item: '受理费', complaint: '未列', form: '6,923.93', sheet: '6,923.93', ok: true },
    ],
    materials: [
      { name: '民事起诉状', pages: 4, uploaded: true },
      { name: '起诉证据清单', pages: 2, uploaded: true },
      { name: '授权委托书', pages: 1, uploaded: true },
      { name: '法定代表人身份证明书', pages: 1, uploaded: true },
      { name: '送达地址确认书', pages: 2, uploaded: true },
      { name: '委托代理合同', pages: 3, uploaded: true },
    ],
    stopNote: '立案流程执行完成（已到预览页，未提交）',
  },

  delivery: {
    smsText:
      '【广州市黄埔区人民法院】恒晟五金诉雅居家具买卖合同纠纷一案（案号：（2026）粤0112民初10427号）已受理，现向您送达《受理案件通知书》《交纳诉讼费用通知书》，请登录人民法院在线服务平台查看。',  // privacy-allow
    receivedAt: '第 3 天 09:12',
    stages: ['解析短信', '下载文书', '匹配案件', '重命名归档', '发送通知'],
    docs: [
      { name: '受理案件通知书.pdf', pages: 2, renamed: '受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf' },  // privacy-allow
      { name: '交纳诉讼费用通知书.pdf', pages: 1, renamed: '交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf' },  // privacy-allow
    ],
    wechat: {
      chat: '文件传输助手',
      bubbles: [
        { kind: 'text', text: '📋 法院文书通知', meta: '案号（2026）粤0112民初10427号 · 2 份文书' },  // privacy-allow
        { kind: 'file', text: '受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf', meta: '2 页 · 168 KB' },  // privacy-allow
        { kind: 'file', text: '交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf', meta: '1 页 · 96 KB' },  // privacy-allow
      ],
      job: { id: 'WDJ-20261208-014', status: 'sent', exitCode: 0, g1: true, g2: true, g3: true },
    },
  },

  archive: {
    products: [
      { name: '1-案卷封面.docx', pages: 1 },
      { name: '2-结案归档登记表.docx', pages: 1 },
      { name: '3-案卷目录.docx', pages: 2 },
      { name: '4-案卷材料.pdf', pages: 22 },
      { name: '5-Final案卷材料.pdf', pages: 25 },
    ],
    items: [
      { code: 'lt_1', name: '案卷封面', required: true, source: '模板生成', done: true },
      { code: 'lt_2', name: '结案归档登记表', required: true, source: '模板生成', done: true },
      { code: 'lt_3', name: '案卷目录', required: true, source: '模板生成', done: true },
      { code: 'lt_4', name: '委托合同、风险告知书', required: true, source: '合同文件夹', done: true },
      { code: 'lt_5', name: '收费凭证', required: false, source: '合同文件夹', done: true },
      { code: 'lt_6', name: '律师办案工作日记', required: true, source: '模板生成', done: true },
      { code: 'lt_7', name: '起诉书、上诉书或答辩书', required: true, source: '案件材料', done: true },
      { code: 'lt_8', name: '阅卷笔录', required: false, source: '案件材料', done: true },
      { code: 'lt_9', name: '会见当事人谈话笔录', required: false, source: '案件材料', done: false },
      { code: 'lt_10', name: '调查材料等案件关联材料', required: false, source: '案件材料', done: true },
      { code: 'lt_11', name: '诉讼保全申请书等', required: false, source: '案件材料', done: true },
      { code: 'lt_12', name: '承办律师代理意见', required: false, source: '案件材料', done: false },
      { code: 'lt_13', name: '集体讨论记录', required: false, source: '案件材料', done: false },
      { code: 'lt_14', name: '出庭通知书', required: false, source: '案件材料', done: true },
      { code: 'lt_15', name: '代理词', required: false, source: '案件材料', done: false },
      { code: 'lt_16', name: '庭审笔录', required: false, source: '案件材料', done: true },
      { code: 'lt_17', name: '判决书、裁定书、调解书', required: true, source: '案件材料', done: true },
      { code: 'lt_18', name: '办案服务质量监督卡', required: true, source: '模板生成', done: true },
      { code: 'lt_19', name: '办案小结', required: true, source: '模板生成', done: true },
      { code: 'lt_20', name: '授权委托证明材料', required: true, source: '合同文件夹', done: true },
    ],
  },
}
