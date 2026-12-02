import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import type { components } from '@/types/api-schema'
import {
  INBOX_SOURCES_KEY,
  browseArchiveFolders,
  inboxArchiveFolderKey,
  listSources,
  updateInboxSource,
} from '../api'

/**
 * 「邮件自动归档」设置弹窗的取数与写入。
 *
 * 两件事在这里就位：来源配置（`auto_archive_root` / `auto_archive_since` / `auto_convert_since`
 * 读写，同一个 PUT 一次提交）与选根目录时的目录浏览。三者都在 /api/v1/inbox 域内，不跨 feature。
 */

/** 消息来源（生成物 MessageSourceOut，含 auto_archive_* 与 auto_convert_since） */
export type InboxSource = components['schemas']['MessageSourceOut']

/**
 * 全部可见来源。
 *
 * 不收窄成「只有 imap」：同一份列表还被其他入口当「来源清单」用，
 * 「哪些来源能配自动归档」是消费方（弹窗）的业务判断。
 */
export function useInboxSources() {
  return useQuery({
    queryKey: INBOX_SOURCES_KEY,
    queryFn: listSources,
    // 来源配置是人工改的慢数据：弹窗开关几次不该每次都重拉
    staleTime: 60_000,
  })
}

/**
 * 归档根目录浏览的某一层（`path` 为空串 = 允许浏览的根目录列表）。
 *
 * `retry: false`：越界 / 不存在后端给 400，重试三次也不会变成存在；
 * 真正的临时故障由弹窗里的「重试」按钮手动触发。
 */
export function useArchiveFolderLevel(sourceId: number, path: string) {
  return useQuery({
    queryKey: inboxArchiveFolderKey(sourceId, path),
    queryFn: () => browseArchiveFolders(sourceId, path),
    staleTime: 60_000,
    retry: false,
  })
}

/**
 * 保存邮件自动化设置（只 PUT 本次表单碰的字段，其余不动）。
 *
 * 成功后失效来源列表：下次打开弹窗要看到刚落盘的配置，顶栏的来源菜单也读这份数据。
 * 失败不在这里 toast——弹窗要把错误与它自己那句「保存归档设置失败」对齐，见调用方。
 */
export function useSaveArchiveSettings() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      id,
      body,
    }: {
      id: number
      body: components['schemas']['MessageSourceUpdateIn']
    }) => updateInboxSource(id, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: INBOX_SOURCES_KEY })
    },
  })
}
