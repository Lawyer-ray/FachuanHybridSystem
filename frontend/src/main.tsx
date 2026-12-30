// 旧 Chromium 内核 polyfill 必须是第一条 import：ESM 按 import 顺序求值，
// 本模块在 react / ky / pdf.js 等业务依赖的模块顶层执行前先把缺失的全局 API 补齐。
import './lib/polyfills'
import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { MutationCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Toaster } from '@/components/ui/sonner'
import App from './App'
import { useAuth } from '@/features/auth'
import { installNativeBridge } from '@/features/copilot/nativeBridge'
import { setupGlobalErrorLogging } from '@/lib/error-logging'
import { setupWebVitals } from '@/lib/web-vitals'
import { errMessage, isCapacityRejection, SessionExpiredError } from '@/lib/errors'
import { setQueryCacheCleaner } from '@/lib/api'
import { installViewportHeightSync } from '@/lib/viewport-height'
import { installThemeSync } from '@/lib/theme'
import './index.css'

setupGlobalErrorLogging()
installViewportHeightSync()
installThemeSync()
void setupWebVitals()
useAuth.getState().init()
installNativeBridge()

const queryClient = new QueryClient({
  // 变更失败的统一兜底：useMutation 自带 onError 的视为局部已处理（跳过），
  // 其余在这里弹一次错误 toast——此前无人兜底的变更失败会被静默吞掉，
  // 用户只看到「点了没反应」。文案与各域局部 onError 的口径一致（errMessage 提取）。
  mutationCache: new MutationCache({
    onError: (error, _variables, _context, mutation) => {
      if (mutation.options?.onError) return
      toast.error(errMessage(error, '操作失败，请稍后重试'))
    },
  }),
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      // 律师工作台高频切窗（复制案号、查微信），默认的焦点重拉会每次齐发
      // 3-5 个请求；各处已有 30-60s staleTime，焦点即时性没有业务诉求。
      // 个别确需焦点刷新的 query 在 useQuery 处单独开。
      refetchOnWindowFocus: false,
      // 会话过期类错误（api.ts 401 刷新失败路径）不重试：重试只会再吃一次 401；
      // 容量拒绝也不自动重放，避免和 HTTP 客户端叠加重试。
      retry: (failureCount, error) =>
        failureCount < 1 && !(error instanceof SessionExpiredError) && !isCapacityRejection(error),
    },
  },
})

// 会话过期（非主动退出）时同样要清 query 缓存：lib 层拿不到 QueryClient，
// 由入口把清理器注入，与 AppNavbar.handleLogout 共用同一条清理路径
setQueryCacheCleaner(() => queryClient.clear())

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
        <Toaster position="top-center" richColors />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
)
