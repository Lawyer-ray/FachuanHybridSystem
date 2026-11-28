/**
 * 模型清单「多旧」的人话表述（纯函数）。
 *
 * 从 `components/AgentModelPicker.tsx` 挪出来：那个文件必须只导出组件，多一个
 * 非组件导出会让 Fast Refresh 失效（`react-refresh/only-export-components`，
 * eslint 门禁 `--max-warnings 0` 直接挂红）。这里是纯函数，放 domain 才既能被
 * 组件 import、又能被单测直测（同 `plain-text.ts` 的理由）。
 */

/**
 * 清单年龄（秒）→ `刚刚` / `N 分钟前` / `N 小时前` / `N 天前`。
 *
 * **只负责措辞，不判断是否过期**：过期与否由后端的 `models_stale` 说，TTL 的真相
 * 在 `backend/apps/agent/backends/qoder_models.py`（各运行时的探测缓存时限、登录
 * 成功即失效都在那里）。前端若拿秒数去比某个阈值，就又多出一份真相——两边一错位，
 * 界面会把新鲜清单标成过期，而这种错只有用户看得见、没有测试会报。
 *
 * 负数与非有限值（时钟回拨 / 字段只解析了一半）一律按「刚刚」：说「-3 秒前」或
 * 「NaN 天前」只会让人以为界面坏了。
 */
export function describeAge(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 60) return '刚刚'
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`
  return `${Math.floor(seconds / 86400)} 天前`
}
