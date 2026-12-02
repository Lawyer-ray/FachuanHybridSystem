import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'

import { errMessage } from '@/lib/errors'

import { listFolderEntries, type FolderOwnerKind } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import {
  byDateDescThenTitle,
  looksLikeCaseFolder,
  looksLikeStageFolder,
  parseDatedFolder,
  pickServiceItems,
  serviceItemStatus,
} from './service-items'
import type { ServiceItem } from './ServiceItemStream'

/**
 * 从合同文件夹里读服务事项（含交付物）。
 *
 * **为什么不另建一张「服务事项」表**：律师每天就在
 * `3-办案/2026.04.27-草拟付款确认书/` 里干活，事项名与日期都写在文件夹名上。
 * 再让他到系统里录一遍是同一件事做两次，且两边一旦不同步就不知道该信哪个。
 *
 * 成本：两次 folder-entries 请求（根 + 事项源目录），都是本地磁盘扫描，
 * 比查一张不存在的表更真实——律师看到的永远是磁盘上的实际状态。
 */
export function useServiceItems(
  kind: FolderOwnerKind,
  ownerId: number | null,
  opts?: {
    /** 用户手动指定的事项源目录（相对路径）；不给则自动识别 */
    sourceSubpath?: string | null
  },
) {
  const source = opts?.sourceSubpath ?? null

  // 根层：用来找「办案」目录
  const roots = useQuery({
    queryKey: [...workbenchKeys.folderEntriesItem(kind, ownerId ?? 0, ''), 'service-roots'],
    queryFn: () => listFolderEntries(kind, ownerId!, ''),
    enabled: ownerId !== null,
    staleTime: 30_000,
    retry: false,
  })

  const rootEntries = useMemo(() => roots.data?.folders ?? [], [roots.data])

  // 事项源目录：手动指定优先，否则按命名约定自动认
  const autoSource = useMemo(() => {
    if (source) return source
    if (rootEntries.length === 0) return null
    // 只认名字，不下探——自动识别只看根层命名（省一次请求）；
    // 认不出时由页面提示用户手动指定，而不是静默扫完全部子目录
    const hit = rootEntries.find((f) => looksLikeCaseFolder(f.name))
    return hit?.subpath ?? null
  }, [source, rootEntries])

  const itemsQuery = useQuery({
    queryKey: [...workbenchKeys.folderEntriesItem(kind, ownerId ?? 0, autoSource ?? ''), 'service-items'],
    queryFn: () => listFolderEntries(kind, ownerId!, autoSource!),
    enabled: ownerId !== null && autoSource !== null,
    staleTime: 30_000,
    retry: false,
  })

  /**
   * 往来源：「邮件往来」目录（合同根下，序号不定：`4-邮件往来` / `5-邮件往来`）。
   *
   * **往来只展示、不导入**：目录就是那一笔往来，读出来就能看、能展开附件、
   * 能就地预览。不需要把它抄成一条记录再存一遍——一导入就有两份真相，
   * 目录改名/挪动后两边就开始漂。手记的日志（`ContractLog`）另说，那是
   * 给没素材的电话答复用的。
   */
  const mailSource = useMemo(() => {
    const hit = rootEntries.find((f) => /邮件往来/.test(f.name))
    return hit?.subpath ?? null
  }, [rootEntries])

  const mailQuery = useQuery({
    queryKey: [...workbenchKeys.folderEntriesItem(kind, ownerId ?? 0, mailSource ?? ''), 'mail-items'],
    queryFn: () => listFolderEntries(kind, ownerId!, mailSource!),
    enabled: ownerId !== null && mailSource !== null,
    staleTime: 30_000,
    retry: false,
  })

  /** 办案 / 邮件往来 的同一套解析：子目录名 = `<日期>-<事项名>` */
  const toItems = useCallback(
    (folders: Array<{ name: string; subpath: string; file_count?: number }>, kindLabel: string): ServiceItem[] =>
      folders
        .filter((kid) => !looksLikeStageFolder(kid.name))
        .map((kid) => {
          const { date, title } = parseDatedFolder(kid.name)
          return { kid, date, title }
        })
        .sort(byDateDescThenTitle)
        .map<ServiceItem>(({ kid, date, title }) => {
          const n = kid.file_count ?? 0
          return {
            date,
            kind: kindLabel,
            title,
            subpath: kid.subpath,
            fileCount: n,
            status: serviceItemStatus(n, date !== ''),
          }
        }),
    [],
  )

  /** 办案下的产物（**周期轴上只上这些**） */
  const workItems: ServiceItem[] = useMemo(
    () => (itemsQuery.data ? toItems(itemsQuery.data.folders ?? [], '办案') : []),
    [itemsQuery.data, toItems],
  )

  /** 往来（邮件往来下的子目录）：**只进事项流，不上周期轴** */
  const mailItems: ServiceItem[] = useMemo(
    () => toItems(mailQuery.data?.folders ?? [], '往来'),
    [mailQuery.data, toItems],
  )

  return {
    /** 事项流用：办案产物 + 往来（页面上再与手记的日志合并） */
    items: [...workItems, ...mailItems].sort(byDateDescThenTitle),
    /** 周期轴用：**只有办案产物**（往来又多又碎，上轴会把刻度挤满） */
    workItems,
    /** 实际使用的事项源目录（自动识别或手动指定） */
    sourceSubpath: autoSource,
    /** 邮件往来目录（没有则不展示往来的空态） */
    mailSource,
    /** 根层里可选的候选源目录（供页面「换个目录」下拉） */
    candidates: rootEntries,
    isLoading: roots.isLoading || itemsQuery.isLoading || mailQuery.isLoading,
    error: roots.error ?? itemsQuery.error ?? mailQuery.error ?? null,
    /** 读失败要显示出来：否则「目录读不到」与「目录是空的」在界面上长得一样 */
    errorText: roots.error
      ? errMessage(roots.error, '读不到合同文件夹')
      : itemsQuery.error
        ? errMessage(itemsQuery.error, '读不到办案目录')
        : mailQuery.error
          ? errMessage(mailQuery.error, '读不到邮件往来目录')
          : null,
  }
}

/**
 * `pickServiceItems` 保留给「需要一次请求拿完」的调用方（目前只有测试与
 * 纯函数复用）；页面走上面的 hook，避免一次扫全部子目录。
 */
export { pickServiceItems }
