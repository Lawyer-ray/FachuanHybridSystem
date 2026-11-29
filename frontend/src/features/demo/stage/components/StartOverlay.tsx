import { Link } from 'react-router'

import { demoPath } from '@/app/paths'

import type { DemoMode } from '../../engine/use-demo-player'

/** 开场选择器：播放 or 引导。两种模式共用同一份剧本，区别只在「谁动手」。 */
export function StartOverlay({ onStart }: { onStart: (mode: DemoMode) => void }) {
  return (
    <div className="fixed inset-0 z-[95] grid place-items-center bg-foreground/30 backdrop-blur-[2px]">
      <div className="w-[min(560px,92vw)] rounded-[16px] border border-border bg-card p-6 shadow-xl">
        <div className="text-[11px] font-semibold tracking-[0.12em] text-muted-foreground">演示模式 · 样例数据</div>
        <h2 className="mt-1 text-[20px] font-semibold">客户来稿 · AI 初审 · 律师复审</h2>
        <p className="mt-2 text-[12.5px] leading-[1.7] text-muted-foreground">
          9 幕，约 3 分钟：客户法务上传合同并留言 → AI 自动初审 → 律师在中国端复审、落修订 → 客户在原上传链接或项目里看到律师定稿；不需要律师再单独发送。
        </p>
        <ul className="mt-3 space-y-1 text-[12px] text-muted-foreground">
          <li>· 客户侧复用真实上传页版式，律师侧复用顾问详情页 + 复审台</li>
          <li>· 真 OnlyOffice 画布 + 真 MCP 法条核验（不可达时标「离线样例」）</li>
          <li>· 定稿后读落盘 docx，逐条对账作者；演示数据不写业务库</li>
        </ul>
        <div className="mt-5 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => onStart('auto')}
            className="inline-flex h-9 items-center rounded-[8px] bg-foreground px-4 text-[13px] font-semibold text-background hover:opacity-85"
          >
            播放演示
          </button>
          <button
            type="button"
            onClick={() => onStart('guide')}
            className="inline-flex h-9 items-center rounded-[8px] border border-border bg-card px-4 text-[13px] font-semibold text-secondary-foreground hover:bg-secondary"
          >
            引导我操作
          </button>
        </div>
        <p className="mt-2 text-[10.5px] text-muted-foreground">引导模式：引擎只高亮下一步，点击和输入由你完成。</p>
        <Link to={demoPath()} className="mt-4 inline-block text-[11.5px] text-muted-foreground underline underline-offset-4 hover:text-foreground">
          返回演示空间
        </Link>
      </div>
    </div>
  )
}
