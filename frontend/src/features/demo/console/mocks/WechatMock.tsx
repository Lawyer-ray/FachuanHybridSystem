/**
 * 外部系统 mock ③：仿真 macOS 微信桌面端（法院送达文书自动推送给「文件传输助手」，律师核验后一键转发给客户）。
 *
 * 视觉真实感：经典微信深色左侧工具栏（#2e2e2e）+ 暖灰会话列表（#ebe9e8）+ 浅灰聊天画布（#f5f5f5）
 * + 微信原色绿气泡（#95ec69）与红标 PDF 文件卡 + 真实 `wechatsend` G1/G2/G3 留痕证据条 + 交互式「一键转发给客户」。
 */

import { useState } from 'react'
import { Check, CheckCircle2, FileText, Folder, Forward, MessageSquare, Search, Users, X } from 'lucide-react'

import { cn } from '@/lib/utils'

const PRIMARY_CHAT = '文件传输助手'
const CLIENT_CHAT = '恒晟五金 · 梁淑贞' // privacy-allow

interface WechatConversation {
  name: string
  initial: string
  preview: string
  time: string
  accent: string
}

const DELIVERY_GATES: { key: 'g1' | 'g2' | 'g3'; label: string }[] = [
  { key: 'g1', label: 'G1 会话标题校验' },
  { key: 'g2', label: 'G2 输入区校验' },
  { key: 'g3', label: 'G3 消息区回执' },
]

interface WechatMockProps {
  chat: string
  bubbles: { kind: 'text' | 'file'; text: string; meta?: string }[]
  job: { id: string; status: string; exitCode: number; g1: boolean; g2: boolean; g3: boolean }
}

export function WechatMock({ chat, bubbles, job }: WechatMockProps) {
  const [forwarded, setForwarded] = useState(false)
  const [selectedChat, setSelectedChat] = useState<string>(chat || PRIMARY_CHAT)

  const conversations: WechatConversation[] = [
    { name: PRIMARY_CHAT, initial: '助', preview: '[文件] 受理案件通知书…', time: '09:12', accent: 'bg-[#07c160] text-white' },
    {
      name: CLIENT_CHAT,
      initial: '梁',
      preview: forwarded ? '[已转发] 受理通知书+缴费提醒' : '黄律师，法院立案有消息了吗？',
      time: forwarded ? '刚刚' : '昨天',
      accent: 'bg-amber-600 text-white',
    },
    { name: '立案协作群', initial: '群', preview: '明天上午十点碰一下', time: '周一', accent: 'bg-sky-600 text-white' },
  ]

  const isClientView = selectedChat === CLIENT_CHAT

  return (
    <div className="overflow-hidden rounded-[10px] border border-border bg-card text-[12px] text-foreground shadow-md">
      {/* 窗口标题条 */}
      <div className="flex items-center gap-1.5 border-b border-border bg-[#ededed] px-3 py-1.5 text-[#1f2937] dark:bg-secondary dark:text-foreground">
        <span className="size-2.5 flex-none rounded-full bg-[#ff5f56]" aria-hidden />
        <span className="size-2.5 flex-none rounded-full bg-[#ffbd2e]" aria-hidden />
        <span className="size-2.5 flex-none rounded-full bg-[#27c93f]" aria-hidden />
        <span className="ml-1.5 text-[11.5px] font-semibold">微信 · 桌面端（wechatsend 本机投递）</span>
        <span className="ml-auto rounded-[4px] border border-status-red/30 bg-status-red-bg px-1.5 py-0.5 text-[10px] font-medium text-status-red">
          演示页 · 未连接真实微信
        </span>
      </div>

      <div className="flex h-[410px]">
        {/* 极左：经典微信深色图标轨 */}
        <div className="flex w-[44px] flex-none flex-col items-center gap-4 bg-[#2e2e2e] py-3 text-neutral-400">
          <div className="grid size-7 place-items-center rounded-[4px] bg-sky-600 text-[11px] font-bold text-white">黄</div>
          <MessageSquare className="size-4 text-[#07c160]" aria-hidden />
          <Users className="size-4 opacity-70" aria-hidden />
          <Folder className="size-4 opacity-70" aria-hidden />
        </div>

        {/* 左：会话列表 */}
        <aside className="hidden w-[152px] flex-none flex-col border-r border-border bg-[#e8e6e5] text-[#1f2937] sm:flex">
          <div className="p-2">
            <div className="flex items-center gap-1.5 rounded-[4px] bg-[#dcdad9] px-2 py-1 text-[10.5px] text-neutral-600">
              <Search className="size-3 flex-none" aria-hidden />
              搜索
            </div>
          </div>
          <ul className="flex-1 overflow-auto">
            {conversations.map((conv) => {
              const active = conv.name === selectedChat
              return (
                <li key={conv.name}>
                  <button
                    type="button"
                    onClick={() => setSelectedChat(conv.name)}
                    className={cn(
                      'flex w-full items-center gap-2 px-2.5 py-2 text-left transition-colors',
                      active ? 'bg-[#c6c5c4]' : 'hover:bg-black/5',
                    )}
                  >
                    <span className={cn('grid size-8 flex-none place-items-center rounded-[4px] text-[12px] font-semibold', conv.accent)}>
                      {conv.initial}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-baseline justify-between gap-1">
                        <span className="truncate text-[11.5px] font-medium text-neutral-900">{conv.name}</span>
                        <span className="shrink-0 text-[9.5px] text-neutral-500">{conv.time}</span>
                      </span>
                      <span className="mt-0.5 block truncate text-[10px] text-neutral-600">{conv.preview}</span>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </aside>

        {/* 右：真实感微信聊天区 */}
        <div className="flex min-w-0 flex-1 flex-col bg-[#f5f5f5] text-[#111827]">
          <div className="flex flex-none items-center gap-2 border-b border-black/10 bg-[#f5f5f5] px-3 py-2">
            <span className="truncate whitespace-nowrap text-[12.5px] font-semibold text-neutral-900">{selectedChat}</span>
            <span className="hidden shrink-0 whitespace-nowrap rounded bg-black/5 px-1.5 py-0.5 text-[10px] text-neutral-500 xl:inline">
              {isClientView ? '律师转发' : '单向下发'}
            </span>
            {!isClientView ? (
              <button
                type="button"
                onClick={() => {
                  setForwarded(true)
                  setSelectedChat(CLIENT_CHAT)
                }}
                className={cn(
                  'ml-auto inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-[5px] px-2.5 py-1 text-[11px] font-medium transition-colors',
                  forwarded
                    ? 'bg-emerald-100 text-emerald-800'
                    : 'bg-[#07c160] text-white hover:bg-[#06ad56]',
                )}
              >
                {forwarded ? <CheckCircle2 className="size-3" /> : <Forward className="size-3" />}
                {forwarded ? '已转发给客户' : '转发给客户'}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setSelectedChat(PRIMARY_CHAT)}
                className="ml-auto shrink-0 whitespace-nowrap rounded-[5px] border border-black/15 bg-white px-2 py-0.5 text-[10.5px] text-neutral-700 hover:bg-neutral-50"
              >
                返回传输助手
              </button>
            )}
          </div>

          <div className="flex-1 space-y-2.5 overflow-auto px-3.5 py-3">
            <div className="text-center">
              <span className="rounded-[3px] bg-black/10 px-2 py-0.5 text-[10px] text-neutral-600">今天 09:12</span>
            </div>
            {isClientView ? (
              <>
                <div className="flex items-start gap-2">
                  <span className="grid size-7 flex-none place-items-center rounded-[4px] bg-amber-600 text-[11px] font-bold text-white">
                    梁
                  </span>
                  <div className="max-w-[260px] rounded-[6px] border border-black/10 bg-white px-3 py-2 text-[12px] text-neutral-900 shadow-xs">
                    黄律师，黄埔法院那边立案有最新进展了吗？
                  </div>
                </div>
                {forwarded ? (
                  <>
                    <div className="flex items-start justify-end gap-2">
                      <div className="max-w-[280px] rounded-[6px] bg-[#95ec69] px-3 py-2 text-[12px] leading-[1.55] text-neutral-900 shadow-xs">
                        梁总您好，黄埔法院已正式受理立案（案号（2026）粤0112民初10427号）。受理通知书和缴费通知书发您，请在 7 日内按通知书缴清一审受理费 6,923.93 元，我方已同步登记日历提醒。{/* privacy-allow */}
                      </div>
                      <span className="grid size-7 flex-none place-items-center rounded-[4px] bg-sky-600 text-[11px] font-bold text-white">
                        黄
                      </span>
                    </div>
                    {bubbles
                      .filter((b) => b.kind === 'file')
                      .map((bubble, idx) => (
                        <div key={idx} className="flex items-start justify-end gap-2">
                          <div className="max-w-[260px] rounded-[6px] border border-black/10 bg-white p-2.5 shadow-xs">
                            <div className="flex items-start gap-2.5">
                              <div className="min-w-0 flex-1">
                                <p className="break-all text-[11.5px] font-medium leading-[1.4] text-neutral-900">{bubble.text}</p>
                                {bubble.meta ? <p className="mt-1 text-[10px] text-neutral-500">{bubble.meta}</p> : null}
                              </div>
                              <span className="grid size-9 flex-none place-items-center rounded-[4px] bg-rose-50 text-rose-600">
                                <FileText className="size-5" aria-hidden />
                              </span>
                            </div>
                          </div>
                          <span className="grid size-7 flex-none place-items-center rounded-[4px] bg-sky-600 text-[11px] font-bold text-white">
                            黄
                          </span>
                        </div>
                      ))}
                  </>
                ) : (
                  <div className="rounded-[6px] border border-dashed border-neutral-300 bg-white/70 p-3 text-center text-[11px] text-neutral-500">
                    切回「文件传输助手」点击右上角绿色「核验无误 · 转发给客户」即可演示一键转发。
                  </div>
                )}
              </>
            ) : (
              bubbles.map((bubble, index) => (
                <div key={`${bubble.kind}-${index}`} className="flex items-start justify-end gap-2">
                  {bubble.kind === 'file' ? (
                    <div className="max-w-[260px] rounded-[6px] border border-black/10 bg-white p-2.5 shadow-xs">
                      <div className="flex items-start gap-2.5">
                        <div className="min-w-0 flex-1">
                          <p className="break-all text-[11.5px] font-medium leading-[1.4] text-neutral-900">{bubble.text}</p>
                          {bubble.meta ? <p className="mt-1 text-[10px] text-neutral-500">{bubble.meta}</p> : null}
                        </div>
                        <span className="grid size-9 flex-none place-items-center rounded-[4px] bg-rose-50 text-rose-600">
                          <FileText className="size-5" aria-hidden />
                        </span>
                      </div>
                    </div>
                  ) : (
                    <div className="max-w-[260px] rounded-[6px] bg-[#95ec69] px-3 py-2 text-neutral-900 shadow-xs">
                      <p className="whitespace-pre-wrap text-[12px] leading-[1.55]">{bubble.text}</p>
                      {bubble.meta ? <p className="mt-1 text-[10px] text-neutral-700/80">{bubble.meta}</p> : null}
                    </div>
                  )}
                  <span className="grid size-7 flex-none place-items-center rounded-[4px] bg-sky-600 text-[11px] font-bold text-white">
                    黄
                  </span>
                </div>
              ))
            )}
          </div>

          {/* 底部投递留痕证据条 */}
          <div className="flex flex-none flex-wrap items-center gap-1.5 border-t border-black/10 bg-white px-3 py-2 text-[10.5px] text-neutral-700">
            <span className="font-semibold text-neutral-500">留痕</span>
            <span className="rounded bg-neutral-100 px-1.5 py-0.5 font-mono font-medium tabular-nums">{job.id}</span>
            <span className="rounded bg-neutral-100 px-1.5 py-0.5 font-mono">{job.status}</span>
            <span
              className={cn(
                'rounded px-1.5 py-0.5 font-mono tabular-nums',
                job.exitCode === 0 ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700',
              )}
            >
              exit {job.exitCode}
            </span>
            {DELIVERY_GATES.map((gate) => (
              <span
                key={gate.key}
                className={cn(
                  'inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px]',
                  job[gate.key] ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700',
                )}
              >
                {gate.label}
                {job[gate.key] ? <Check className="size-2.5" aria-hidden /> : <X className="size-2.5" aria-hidden />}
              </span>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
