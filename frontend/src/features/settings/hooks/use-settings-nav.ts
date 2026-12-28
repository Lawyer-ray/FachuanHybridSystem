/**
 * 设置页路由参数同步（?section=...&cat=...）与社交回调兼容（?bound=...）。
 *
 * - URL 带 `?bound=`（飞书/微信等社交登录绑定回调）时自动落到 `account` 分区，
 *   保留 `bound` 参数交给 BindingsPanel 消费后自行清理；
 * - 切分区使用 `replace: true`，避免在设置页内切换十几个配置分类时把浏览器历史塞满。
 */

import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { SettingsSection } from '../types'

const VALID_SECTIONS = new Set<SettingsSection>(['general', 'account', 'config'])

export function useSettingsNav() {
  const [searchParams, setSearchParams] = useSearchParams()

  const boundParam = searchParams.get('bound')
  const rawSection = searchParams.get('section')
  const rawCategory = searchParams.get('cat')

  const section: SettingsSection = useMemo(() => {
    if (boundParam) return 'account'
    if (rawSection && VALID_SECTIONS.has(rawSection as SettingsSection)) {
      return rawSection as SettingsSection
    }
    return 'general'
  }, [boundParam, rawSection])

  const activeCategory: string | null = section === 'config' && rawCategory ? rawCategory : null

  const selectSection = useCallback(
    (nextSection: SettingsSection, category?: string | null) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          if (nextSection === 'general') {
            next.delete('section')
            next.delete('cat')
          } else {
            next.set('section', nextSection)
            if (nextSection === 'config' && category) {
              next.set('cat', category)
            } else {
              next.delete('cat')
            }
          }
          return next
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )

  return { section, activeCategory, selectSection }
}
