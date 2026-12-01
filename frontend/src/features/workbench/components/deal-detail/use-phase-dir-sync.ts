import { useCallback } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import {
  copyFolderEntry,
  createFolderEntry,
  deleteFolderEntry,
  listFolderEntries,
  renameFolderEntry,
  type FolderOwnerKind,
} from '../../api'
import { stripOrderPrefix } from './service-items'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { leafOf, parentDirOf, type StageDirPlan } from './special-phase-dirs'

/**
 * 执行 `planStageDirs` 给出的目录计划：建目录 / 改目录名。
 *
 * **为什么必须串行**：计划是「先父后子」的先序（嵌套模式下父目录先建，子目录才
 * 有地方落），并且编号回收会有 `3-起草 → 2-起草` 这类"上一步腾出的位置"。并发
 * 发出去就会出现「目标已存在」的假失败。
 *
 * **失败不吞**：一次保存可能牵动十几个目录，逐条 fail 会让律师只看到最后一条。
 * 所以全部跑完再汇总——成功报一句、失败列名字（律师能自己去文件夹卡里补），
 * 并把失败/需手动的阶段 key 交回调用方，让它**保留旧 `dir`**，这样界面上仍然
 * 显示磁盘上真实存在的那条路径，不会指着一个不存在的目录。
 *
 * 幂等：建目录撞上"已存在"不算失败（同一棵树重复保存、两个窗口同时保存都会撞）。
 */
export interface DirSyncResult {
  /** 成功的阶段 key → 新目录 */
  ok: Map<string, string>
  /** 失败或被跳过的阶段名（给人看） */
  failed: string[]
}

const ALREADY_THERE = /已存在|exists|already/i

export function usePhaseDirSync(kind: FolderOwnerKind, ownerId: number | null) {
  const qc = useQueryClient()

  /**
  * 阶段被删掉后它留下的目录：**空的才删，有文件的一律保留**。
  *
  * 删阶段是个纯前端动作（树上少一个节点），但磁盘上的夹子会变成孤儿。三种情况：
  * - 目录已经不在了（编号回收时 rename 走了）→ 列目录会 404，跳过；
  * - 目录空了（刚设计完、还没来得及放文件）→ 删掉，不让办案目录越用越脏；
  * - 目录里有文件 → **绝不删**，报出来让律师自己决定（可能有正在用的稿子）。
  */
  const cleanupOrphanDirs = useCallback(
    async (dirs: string[]): Promise<{ removed: number; kept: string[] }> => {
      let removed = 0
      const kept: string[] = []
      if (ownerId === null || dirs.length === 0) return { removed, kept }
      for (const dir of dirs) {
        try {
          const res = await listFolderEntries(kind, ownerId, dir)
          const empty = (res.folders ?? []).length === 0 && (res.files ?? []).length === 0
          if (!empty) {
            kept.push(dir)
            continue
          }
          await deleteFolderEntry(kind, ownerId, dir)
          removed += 1
        } catch {
          /* 已经不在了（删除前先 rename 走了等）：跳过 */
        }
      }
      if (removed > 0) void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries(kind, ownerId) })
      if (kept.length > 0) {
        toast.info(`${kept.length} 个阶段目录里还有文件，已保留`, {
          description: `${kept.join('、')}——不再对应任何阶段，不需要就自己去删除或挪走。`,
        })
      }
      return { removed, kept }
    },
    [kind, ownerId, qc],
  )

  const syncDirs = useCallback(
    async (plan: StageDirPlan): Promise<DirSyncResult> => {
      const ok = new Map<string, string>()
      const failed: string[] = []
      if (ownerId === null || plan.ops.length === 0) return { ok, failed }

      let made = 0
      let moved = 0
      /**
       * 建之前先看一眼父目录里已有什么：律师可能早在 Finder 里把 `1-尽职调查`
       * 建好了（名字与我们要建的一字不差）。不查就会再建一个同名的 → 磁盘上
       * 两个 `1-尽职调查`，文件不知道该进哪个。故**只看同名、只看叶子**：
       * 名字不一样就不抢（那是另一个位置/另一个人的命名习惯）。
       */
      const existing = new Map<string, Set<string>>()
      const namesIn = async (dir: string) => {
        const hit = existing.get(dir)
        if (hit) return hit
        const set = new Set<string>()
        try {
          const res = await listFolderEntries(kind, ownerId, dir)
          for (const f of res.folders ?? []) set.add(f.name)
        } catch {
          /* 列不出来就当空：后续 mkdir 会自己报错 */
        }
        existing.set(dir, set)
        return set
      }

      for (const op of plan.ops) {
        try {
          if (op.kind === 'mkdir') {
            const parent = parentDirOf(op.to)
            const leaf = leafOf(op.to)
            const names = await namesIn(parent)
            if (names.has(leaf)) {
              ok.set(op.key, op.to) // 已经在了：认领，不重复建
              continue
            }
            /**
             * 同名不同编号：律师早就在 Finder 里建了 `尽调`，而系统要的是
             * `1-尽调`。先**认领**（按名字判定是同一个阶段），再把它改成编号式——
             * 两边都新建就会出现两个装同一种东西的目录。
             */
            const same = [...names].find((n) => stripOrderPrefix(n) === op.name)
            if (same) {
              await renameFolderEntry(kind, ownerId, parent ? `${parent}/${same}` : same, leaf)
              moved += 1
              ok.set(op.key, op.to)
              continue
            }
            await createFolderEntry(kind, ownerId, parent, leaf)
            made += 1
          } else if (op.kind === 'rename') {
            await renameFolderEntry(kind, ownerId, op.from!, leafOf(op.to))
            moved += 1
          } else {
            /**
             * 换父目录（平铺 ↔ 嵌套切换）：后端没有 move 路由，用已提交的
             * 「复制 + 软删除」拼——`folder-delete` 是把目录移进 `_已删除/`，
             * 所以中途失败也只是多一份副本，不会丢文件。复制过来可能被
             * "同名加序号"，再 rename 回目标名。
             */
            const copied = await copyFolderEntry(kind, ownerId, op.from!, parentDirOf(op.to))
            if (copied.name !== leafOf(op.to)) {
              await renameFolderEntry(kind, ownerId, copied.subpath, leafOf(op.to))
            }
            await deleteFolderEntry(kind, ownerId, op.from!)
            moved += 1
          }
          ok.set(op.key, op.to)
        } catch (e) {
          // 目录本来就在 = 幂等命中，不是错误
          if (ALREADY_THERE.test(errMessage(e, ''))) ok.set(op.key, op.to)
          else failed.push(op.name)
        }
      }

      if (ok.size > 0) void qc.invalidateQueries({ queryKey: workbenchKeys.folderEntries(kind, ownerId) })

      const parts = [made > 0 ? `新建 ${made} 个` : '', moved > 0 ? `改名/搬移 ${moved} 个` : ''].filter(Boolean)
      if (parts.length > 0) {
        toast.success('阶段目录已同步', { description: parts.join(' · ') })
      }
      if (failed.length > 0) {
        toast.error(`${failed.length} 个阶段目录没同步`, {
          description: `${failed.join('、')}——可在右栏「合同文件夹」里手动建/改，或稍后重试保存。`,
        })
      }
      return { ok, failed }
    },
    [kind, ownerId, qc],
  )

  return { syncDirs, cleanupOrphanDirs }
}
