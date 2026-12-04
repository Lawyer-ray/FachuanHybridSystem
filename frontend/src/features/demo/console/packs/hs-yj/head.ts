/** 素材包 · 抬头与当事人（换素材只改这里与同目录其余分片）。 */

import type { LitigationPack } from '../../types'

type Part = Pick<LitigationPack, 'id' | 'title' | 'cause' | 'court' | 'amount' | 'principal' | 'penalty' | 'filingFee' | 'demoNote' | 'parties'>

export const HS_YJ_HEAD: Part = {
  id: 'hs-yj',
  title: `恒晟五金诉雅居家具买卖合同纠纷`,  // privacy-allow
  cause: '买卖合同纠纷',
  court: '广州市黄埔区人民法院',
  amount: 374_928.87,
  principal: 348_000,
  penalty: 26_928.87,
  filingFee: 6_923.93,
  demoNote: '演示数据 · 当事人与案号均为虚构 · 法穿测试集（评委修改版）V2_20261204',

  parties: [
    {
      role: '原告',
      name: '广州恒晟五金制品有限公司',  // privacy-allow
      code: '91440101MA7K2P9D3F',
      legal: '邓志强',
      phone: '020-3298****',
      address: '广州市黄埔区永和街新业路26号',
    },
    {
      role: '被告',
      name: '佛山市顺德区雅居家具制造有限公司',  // privacy-allow
      code: '91440606MA4L6T2B8N',
      legal: '何锦荣',
      phone: '0757-2813****',
      address: '佛山市顺德区乐从镇罗沙工业区兴业三路11号',
    },
  ],

}
