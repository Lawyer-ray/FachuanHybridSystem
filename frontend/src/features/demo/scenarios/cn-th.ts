/**
 * 中泰全流程演示 · 10 幕剧本。
 *
 * 每一步只描述「人想干什么」（移到哪、点哪、打什么字），怎么点是引擎的事。
 * `do` 的动作名必须在 `DemoCollabPage` 的 actions 里存在；找不到会当场抛错，
 * 绝不允许「点了没反应」这种静默失败。
 */

import { DEMO_TARGETS as T } from '../types'
import type { Scenario } from '../types'

export const CN_TH_SCENARIO: Scenario = {
  id: 'cn-th',
  title: '中泰跨境顾问 · 全流程',
  beats: [
    {
      id: 'intake',
      title: '立项',
      steps: [
        { do: 'say', text: '某精密制造要在泰国设厂，先立一个保安服务跨境顾问项目。' },
        { do: 'move', to: T.projectHeader, ms: 500 },
        { do: 'wait', ms: 900 },
        { do: 'say', text: '服务期、团队、服务事项，从第一天就在同一张卡上。' },
      ],
    },
    {
      id: 'open',
      title: '来稿归位 · 打开合同',
      steps: [
        { do: 'say', text: '客户来稿自动落在合同文件夹里，不用再问「最新版是哪份」。' },
        { do: 'move', to: T.folderRow, ms: 450 },
        { do: 'click' },
        { do: 'do', action: 'openContract' },
        { do: 'wait', ms: 1200 },
      ],
    },
    {
      id: 'peer',
      title: '泰方同开',
      steps: [
        { do: 'say', text: '泰国合作所的 Somchai 同时打开了这份合同。' },
        { do: 'move', to: T.invitePeer, ms: 450 },
        { do: 'click' },
        { do: 'do', action: 'invitePeer' },
        { do: 'wait', ms: 2600 },
        { do: 'say', text: '右上角两个人，是 OnlyOffice 自己认出来的协作者。' },
      ],
    },
    {
      id: 'thai',
      title: '泰方指出问题',
      steps: [
        { do: 'say', text: '他把第 4 条改成「持泰国保安服务许可证 + 外籍保安须符合 FBA」。' },
        { do: 'do', action: 'thaiRevision' },
        { do: 'wait', ms: 2400 },
        { do: 'say', text: '这是真实修订：作者署名 Somchai，不是画上去的。' },
      ],
    },
    {
      id: 'verify',
      title: '把依据取回来',
      steps: [
        { do: 'say', text: '为什么外籍保安要另办许可？去法源取原文，不靠 AI 背法条。' },
        { do: 'move', to: T.verifyBtn, ms: 450 },
        { do: 'click' },
        { do: 'do', action: 'verify' },
        { do: 'wait', ms: 1600 },
        { do: 'say', text: 'FBA 第 8 条：保安服务属受限业务，须取得外商经营许可证。' },
      ],
    },
    {
      id: 'ai',
      title: 'AI 出稿',
      steps: [
        { do: 'say', text: '主办把要求说清楚，AI 只负责起草，不负责拍板。' },
        { do: 'move', to: T.assistantInput, ms: 450 },
        { do: 'click' },
        { do: 'type', to: T.assistantInput, text: '按《外商经营法》第 8 条改第 4 条，并给第 7 条补仲裁地和语言', cps: 22 },
        { do: 'move', to: T.assistantSend, ms: 350 },
        { do: 'click' },
        { do: 'do', action: 'aiReply' },
        { do: 'wait', ms: 2200 },
      ],
    },
    {
      id: 'reject',
      title: '协办驳回',
      steps: [
        { do: 'say', text: '王敏不同意 AI 的改法：客户要 3+27 结构。' },
        { do: 'move', to: `${T.revisionAi}-reject`, actor: 'wang', ms: 450 },
        { do: 'click' },
        { do: 'do', action: 'rejectRevision' },
        { do: 'wait', ms: 900 },
        { do: 'say', text: '不同意见也留痕，不是一言堂。' },
      ],
    },
    {
      id: 'accept',
      title: '合伙人拍板',
      steps: [
        { do: 'say', text: '陈律师看过泰方依据，接受第 4 条修订。' },
        { do: 'move', to: `${T.revisionSomchai}-accept`, actor: 'chen', ms: 450 },
        { do: 'click' },
        { do: 'do', action: 'acceptRevision' },
        { do: 'wait', ms: 1000 },
        { do: 'say', text: '谁拍的板，写在这一行里。' },
      ],
    },
    {
      id: 'save',
      title: '定稿',
      steps: [
        { do: 'say', text: '两家律师改的是同一份稿子，保存就是定稿。' },
        { do: 'move', to: T.saveBtn, ms: 450 },
        { do: 'click' },
        { do: 'do', action: 'save' },
        { do: 'wait', ms: 2400 },
      ],
    },
    {
      id: 'evidence',
      title: '全程留痕',
      steps: [
        { do: 'say', text: '最后不靠嘴说：打开落盘的 docx，看每一笔是谁改的。' },
        { do: 'do', action: 'showEvidence' },
        { do: 'wait', ms: 1600 },
        { do: 'say', text: '上海与曼谷，同一份稿子；从立项到定稿，每一笔都有出处。' },
      ],
    },
  ],
}
