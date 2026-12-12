import { useState } from 'react'
import { Scissors } from 'lucide-react'
import type { MidPageCut, RotDeg } from '../../types'
import { MidPageCutDialog } from './MidPageCutDialog'

/**
 * 页卡上的「页内切点」标记：一条贯穿页面的虚线 + 线端小标签（机器的结论摘要）。
 *
 * ## 坐标系：完全复用定位框那一套，不另建
 *
 * 挂载点就是 `PageCell` 里那个 `relative w-full` 的页体盒子（`boxRef`，定位框的
 * `left: x*100%` 也以它为基准），所以这里同样用百分比定位。唯一多出来的换算是
 * **y 是千分比**（后端口径 0–1000，1000 = 页底），不是 `PositionedBlock.rect` 的 0–1：
 * 除 1000 再乘 100 才是 CSS 的百分比。少除这一步，切点会飞到页面底部之外。
 *
 * ## 颜色与「看起来像哪种框」
 *
 * 用 `status-yellow`（琥珀）而不是中性色：这条线的语义是「提醒 / 待办」——机器认为这里
 * 另有材料，要不要分开是律师的决定，正是 DESIGN 里黄色那一档。中性色也不行：页体是
 * 白底位图，`primary`/`foreground` 在暗色主题下变成近白，白线画在白纸上等于没画，
 * 而四个 status 色的色值在明暗两个主题下是同一份（见 `index.css`），它是唯一两类主题
 * 都看得见的家族。
 *
 * 代价：定位框的「推算」档也在用琥珀（`PageCell.hitBoxClass` 的 `border-status-yellow/60`
 * 虚线框），双引擎副框也是虚线琥珀。所以区分不靠色相（同一档语义下本来就没别的颜色
 * 可选），而靠三件定位框从不做的事：① 横贯**整页宽度**（框总是局部矩形）；② 线宽 2px
 * （框是 1px）；③ 徽标用 DESIGN 的提醒配方（`bg-status-yellow-bg` + `text-status-yellow-fg`），
 * 而框从不配徽标。
 *
 * ## 只做可视化
 *
 * 点标签只弹说明框（`MidPageCutDialog`），**不给**「一键切开」：后端还不能按 y 真切开
 * （见 `backend/apps/pdf_splitting/DISPATCH.md` 第八节），按钮摆出来只能是假动作。
 * 说明框的状态放在本组件里而不是上提到 Flow：一次只可能开一个（模态锁着），
 * 不必为此给 PageCell / Flow 加一条回调（那两个都已接近规模红线）。
 */
export function MidPageCutOverlay({ cuts, rotation = 0 }: { cuts: MidPageCut[]; rotation?: RotDeg }) {
  const [opened, setOpened] = useState<MidPageCut | null>(null)

  return (
    <>
      {cuts.map((cut, index) => {
        const { vertical, pct } = cutAxis(cut.y, rotation)
        // 标签文字：优先用机器判出的标题（新材料的第一行）；没判出标题也要有个可点的
        // 把手，否则律师看到一条无人认领的横线，不知道它是什么。
        const label = cut.title || '页内另起一份材料'
        return (
          <div
            key={`${cut.y}-${index}`}
            // 线本身 pointer-events-none：页卡是可框选的正文区（select-text），
            // 一条横贯全页的透明热区会把拖选、取字拖框全吃掉
            className={
              vertical
                ? 'pointer-events-none absolute inset-y-0 w-0'
                : 'pointer-events-none absolute inset-x-0 h-0'
            }
            style={vertical ? { left: `${pct}%` } : { top: `${pct}%` }}
          >
            <div
              className={
                vertical
                  ? 'h-full w-0 border-l-2 border-dashed border-status-yellow'
                  : 'h-0 w-full border-t-2 border-dashed border-status-yellow'
              }
            />
            <button
              type="button"
              // title 放机器给的依据：不想点开弹窗时，悬停就能知道「凭什么判这里」
              title={cut.reason || '点击查看机器判断'}
              // 页卡上挂了取字拖框 / 选页 / 记来源这几套 pointer 交互，冒泡上去就会
              // 顺带记一次页码或开一个 OCR 框——点标签只该开说明框
              onPointerDown={(e) => e.stopPropagation()}
              onPointerUp={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation()
                setOpened(cut)
              }}
              className={
                vertical
                  ? 'pointer-events-auto absolute left-0 top-1 flex max-w-[60%] cursor-pointer items-center gap-1 rounded-tag border border-status-yellow/60 bg-status-yellow-bg px-1 text-micro leading-4 text-status-yellow-fg'
                  : 'pointer-events-auto absolute right-1 top-0 flex max-w-[60%] -translate-y-full cursor-pointer items-center gap-1 rounded-tag border border-status-yellow/60 bg-status-yellow-bg px-1 text-micro leading-4 text-status-yellow-fg'
              }
            >
              <Scissors className="h-3 w-3 flex-none" />
              {/* 超长标题截断：页卡很窄，标签占满半页就会盖住正文 */}
              <span className="truncate">{label}</span>
            </button>
          </div>
        )
      })}

      <MidPageCutDialog cut={opened} onClose={() => setOpened(null)} />
    </>
  )
}

/**
 * 千分比切点 → 覆盖层位置。
 *
 * 页旋转时页体是按转正后的方向重绘的（`PdfPageView` 把 rotation 交给 pdf.js 渲染），
 * 而钩子里的坐标仍是**转正前**那套——定位框因此都要过 `rotateNormRect`。同一条映射用到
 * 线上：绕页心转 90°/270° 时横线变成竖线，180° 则是上下翻转。
 * 不做这一步的话，转过的页上切点会出现在页面的对角位置。
 */
function cutAxis(y: number, rotation: RotDeg): { vertical: boolean; pct: number } {
  const norm = y / 1000
  if (rotation === 90) return { vertical: true, pct: (1 - norm) * 100 }
  if (rotation === 180) return { vertical: false, pct: (1 - norm) * 100 }
  if (rotation === 270) return { vertical: true, pct: norm * 100 }
  return { vertical: false, pct: norm * 100 }
}
