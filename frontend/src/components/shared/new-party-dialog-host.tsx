import { lazy, Suspense } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { preloadPartyPages } from '@/app/preload'

/**
 * 壳层的「新建当事人」弹窗宿位：按需加载当事人域 + 建档后同步各处缓存。
 *
 * ═══ 为什么单独一个文件 ═══
 * `AppNavbar` 早过 350 行软红线，而这里的十来行**每行都是坑的口径**（chunk 边界、
 * 失效哪几个缓存），塞回导航栏会把它推向硬红线。所以按职责抽出来：导航栏只管
 * 「点哪一项开哪个弹窗」，这里管「这个弹窗从哪加载、建完刷新什么」。
 *
 * ═══ 为什么是动态 import ═══
 * 壳层是全站首屏 chunk。静态引 `@/features/party` 会把当事人列表页 + 360 详情页
 * 一并钉进首屏（`features/party/index.ts` 头部写过这条代价）。这里用的是 `app/preload.ts`
 * 的 `preloadPartyPages`（**同一个 `import()`**，不是另写一份），所以：
 * 点开一次建档弹窗 → 该 chunk 已在缓存里 → 随后进「当事人」页是秒开，不多下一次。
 *
 * ═══ 建完刷新什么 ═══
 * - `['party']`：当事人库列表（`partyListKeys.list`）；
 * - `['wb-party-search']`：项目编辑页 / 新建项目对话框里「搜索客户」的下拉。
 * 不刷这两个，刚建的人在本次会话里搜不到，用户会以为没建成。
 */
const PartyCreateDialogLazy = lazy(() =>
  preloadPartyPages().then((m) => ({ default: m.PartyCreateDialog })),
)

export function NewPartyDialogHost({
  open,
  onOpenChange,
  defaultSide,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  /** 建档身份：壳层没有声明身份，默认给「我方」，弹窗里可改 */
  defaultSide?: 'ours' | 'theirs'
}) {
  const queryClient = useQueryClient()
  if (!open) return null
  return (
    <Suspense fallback={null}>
      <PartyCreateDialogLazy
        open
        onOpenChange={onOpenChange}
        defaultSide={defaultSide}
        onCreated={(created) => {
          toast.success(`已建档：${created.name}`)
          void queryClient.invalidateQueries({ queryKey: ['party'] })
          void queryClient.invalidateQueries({ queryKey: ['wb-party-search'] })
        }}
      />
    </Suspense>
  )
}
