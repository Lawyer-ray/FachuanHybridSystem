/**
 * 画中画里的「曼谷同事」页面：一个真实的 DS 客户端，演示身份 Somchai。
 *
 * 它只做三件事：打开同一份 demo 合同、告诉主窗「我 ready 了」、收到指令后
 * 用插件桥落一条修订。**不改任何业务数据**——demo 域的文件是会话副本。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'

import { OfficeView, type OfficeEditorHandle, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'

const FILE_NAME = '泰国工厂保安服务合同（中英双语）.docx'

export function DemoPeerPage() {
  const [params] = useSearchParams()
  const sid = params.get('sid') ?? ''
  const [handle, setHandle] = useState<OfficeEditorHandle | null>(null)
  const [hint, setHint] = useState('正在打开文档…')
  const handleRef = useRef<OfficeEditorHandle | null>(null)

  const onPluginMessage = useCallback((m: PluginBridgeMessage) => {
    if (m.type === 'ready' || m.type === 'hello') {
      // **插件握手成功才叫 ready**：宿主只等编辑器 ready 就发落笔指令时，
      // 插件可能还没装上，消息会被静默丢掉（演示里表现为「泰方没改」）。
      setHint('已连接 · 插件就绪')
      window.parent?.postMessage({ source: 'demo-peer', type: 'ready' }, window.location.origin)
    }
    if (m.type === 'applied') {
      const ok = m.result?.ok
      setHint(ok ? '已落笔 · 修订中' : `落笔失败：${m.result?.reason ?? '未知原因'}`)
      window.parent?.postMessage({ source: 'demo-peer', type: ok ? 'applied' : 'error' }, window.location.origin)
    }
  }, [])

  useEffect(() => {
    function onMessage(e: MessageEvent) {
      if (e.origin !== window.location.origin) return
      const d = e.data as { source?: string; action?: string; payload?: Record<string, unknown> }
      if (d?.source !== 'demo-host') return
      if (d.action === 'thai-revision' && handleRef.current) {
        setHint('正在改写第 4 条…')
        handleRef.current.sendToPlugin('apply-revision', undefined, {
          orig: '乙方应保证其保安人员具备相应资质。',
          sug: '乙方应保证其保安人员持有泰国保安服务许可证；聘用外籍保安须符合《外商经营法》第八条。',
        })
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  if (!sid) return <div className="grid h-full place-items-center text-[12px] text-muted-foreground">缺少演示会话</div>

  return (
    <div className="flex h-screen min-h-0 flex-col bg-[#f6f6f7]">
      <div className="flex flex-none items-center gap-2 border-b border-border-light bg-card px-3 py-1.5">
        <span className="size-1.5 rounded-full bg-status-green" />
        <span className="text-[11.5px] font-semibold">Somchai · 曼谷</span>
        <span className="ml-auto text-[10.5px] text-muted-foreground">{hint}</span>
      </div>
      <div className="min-h-0 flex-1">
        <OfficeView
          fileUrl={`/api/v1/onlyoffice/demo/${encodeURIComponent(sid)}/file`}
          fileName={FILE_NAME}
          mode="edit"
          demoActor="somchai"
          onEditorReady={(h) => {
            handleRef.current = h
            setHandle(h)
            if (h) setHint('编辑器已打开 · 等待插件握手…')
          }}
          onStateChange={(st) => {
            if (st === 'error' || st === 'disabled') {
              setHint('编辑器打开失败')
              window.parent?.postMessage({ source: 'demo-peer', type: 'error' }, window.location.origin)
            }
          }}
          onPluginMessage={onPluginMessage}
        />
      </div>
      <div className="flex-none border-t border-border-light bg-card px-3 py-1 text-[10px] text-muted-foreground">
        {handle ? '演示身份：Somchai（仅 demo 域）' : '等待编辑器…'}
      </div>
    </div>
  )
}
