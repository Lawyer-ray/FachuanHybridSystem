/**
 * 客户法务 → AI 初审 → 律师复审 → 客户回原链接/项目查看 · 9 幕剧本。
 *
 * 重点：律师**没有「发送给客户」这一步**。定稿后，客户法务打开原来的上传
 * 链接就能看到修订结果；或者律师给他开一个项目账号，登录后看自己的项目；
 * 也可以由律师直接把文件发到微信。
 *
 * 每一步只描述「人想干什么」，怎么点由引擎决定；`do` 的动作必须在页面里注册，
 * 否则当场抛错暂停（绝不「点了没反应」）。
 */

import { DEMO_TARGETS as T } from '../types'
import type { Scenario } from '../types'

const CLIENT_NOTE =
  '我们泰国工厂要换保安服务商，这是对方发来的中英双语合同。请重点看：外籍保安能不能用、要不要办许可、争议解决能不能在曼谷仲裁。麻烦今天出一版修订。'

export const CN_TH_SCENARIO: Scenario = {
  id: 'cn-th',
  title: '客户来稿 · AI 初审 · 律师复审 · 客户回原链接看结果',
  beats: [
    {
      id: 'upload',
      title: '客户法务上传合同',
      steps: [
        { do: 'say', text: '客户法务收到律师发的一对一上传链接，不用注册、不用装客户端。', actor: 'client' },
        { do: 'move', to: T.clientUpload, actor: 'client', ms: 500 },
        { do: 'click', actor: 'client' },
        { do: 'do', action: 'clientAttach' },
        { do: 'wait', ms: 500 },
        { do: 'say', text: '合同选中后，把项目背景一次说清楚——这段留言会直接进律师的项目页。', actor: 'client' },
        { do: 'move', to: T.clientRemark, actor: 'client', ms: 450 },
        { do: 'click', actor: 'client' },
        { do: 'type', to: T.clientRemark, text: CLIENT_NOTE, actor: 'client', cps: 30 },
      ],
    },
    {
      id: 'submit',
      title: '提交材料',
      steps: [
        { do: 'move', to: T.clientSubmit, actor: 'client', ms: 400 },
        { do: 'click', actor: 'client' },
        { do: 'do', action: 'clientSubmit' },
        { do: 'wait', ms: 2600 },
        { do: 'say', text: '提交即触发 AI 初审；客户只看到「已提交，律师收到后会与您联系」。', actor: 'client' },
      ],
    },
    {
      id: 'project',
      title: '律师收到材料',
      steps: [
        { do: 'do', action: 'openProject' },
        { do: 'say', text: '律师这边不用去翻邮箱：材料已经落在顾问项目里，留言也在卡上。', actor: 'zhang' },
        { do: 'move', to: T.materialCard, actor: 'zhang', ms: 500 },
        { do: 'wait', ms: 900 },
        { do: 'say', text: 'AI 已经按泰国法 playbook 过了一遍，出了 3 条建议。', actor: 'zhang' },
      ],
    },
    {
      id: 'review',
      title: '打开复审台',
      steps: [
        { do: 'move', to: T.startReview, actor: 'zhang', ms: 450 },
        { do: 'click', actor: 'zhang' },
        { do: 'do', action: 'startReview' },
        { do: 'wait', ms: 2200 },
        { do: 'say', text: '这是真实的合同复审页：左栏建议、中间 OnlyOffice 画布、右边助手。', actor: 'zhang' },
      ],
    },
    {
      id: 'accept',
      title: '律师复审第 1 条',
      steps: [
        { do: 'say', text: '第 1、7 条最关键：外籍保安和经营许可、仲裁机构缩写，先看依据再决定。', actor: 'zhang' },
        { do: 'move', to: `${T.revision1}-accept`, actor: 'zhang', ms: 450 },
        { do: 'click', actor: 'zhang' },
        { do: 'do', action: 'acceptFinding' },
        { do: 'wait', ms: 700 },
      ],
    },
    {
      id: 'edit',
      title: '律师落笔第 4 条',
      steps: [
        { do: 'say', text: 'AI 只是建议；真正的修订由律师落笔，作者是律师本人。', actor: 'zhang' },
        { do: 'move', to: T.lawyerEdit, actor: 'zhang', ms: 450 },
        { do: 'click', actor: 'zhang' },
        { do: 'do', action: 'lawyerEdit' },
        { do: 'wait', ms: 2400 },
        { do: 'say', text: '画布上长出修订痕迹，作者是张律师——第 7 条中英文都把机构统一成 TAI，客户最后看到的也是这一版。', actor: 'zhang' },
      ],
    },
    {
      id: 'verify',
      title: '把依据取回来',
      steps: [
        { do: 'say', text: '为什么外籍保安要另办许可？去法源取原文，不靠 AI 背法条。', actor: 'zhang' },
        { do: 'move', to: T.verifyBtn, actor: 'zhang', ms: 450 },
        { do: 'click', actor: 'zhang' },
        { do: 'do', action: 'verify' },
        { do: 'wait', ms: 1600 },
        { do: 'say', text: 'MCP 真调 BARLC：FBA 第 8 条，受限业务须取得外商经营许可证。', actor: 'zhang' },
      ],
    },
    {
      id: 'final',
      title: '定稿与留痕',
      steps: [
        { do: 'say', text: '律师认可后直接保存定稿；不需要再点「发送给客户」。', actor: 'zhang' },
        { do: 'move', to: T.reviewFinalize, actor: 'zhang', ms: 450 },
        { do: 'click', actor: 'zhang' },
        { do: 'do', action: 'finalize' },
        { do: 'wait', ms: 1600 },
        { do: 'say', text: '定稿落盘；最后不靠嘴说，打开 docx 看每一笔是谁改的。', actor: 'zhang' },
        { do: 'do', action: 'showEvidence' },
        { do: 'wait', ms: 1200 },
        { do: 'say', text: '客户上传、AI 初审、律师落笔——每一步都有出处。', actor: 'zhang' },
      ],
    },
    {
      id: 'client-view',
      title: '客户回原链接看结果',
      steps: [
        { do: 'say', text: '律师定稿后，客户法务打开原来的上传链接就能看到改了什么——不用再单独发送。', actor: 'client' },
        { do: 'move', to: T.roleClient, actor: 'client', ms: 400 },
        { do: 'click', actor: 'client' },
        { do: 'wait', ms: 800 },
        { do: 'say', text: '同一个链接，客户看到的不是编辑器，是律师定稿后的修订清单。', actor: 'client' },
        { do: 'move', to: T.clientProject, actor: 'client', ms: 450 },
        { do: 'click', actor: 'client' },
        { do: 'wait', ms: 800 },
        { do: 'say', text: '或者律师给他开一个项目账号，登录后能看自己的项目；也可以直接微信发文件。', actor: 'client' },
      ],
    },
  ],
}
