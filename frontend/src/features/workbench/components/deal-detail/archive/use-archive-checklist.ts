import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import {
  clearAllArchiveMaterials,
  deleteArchiveMaterial,
  generateArchiveFolder,
  getArchiveChecklist,
  learnArchiveRules,
  moveArchiveMaterial,
  openArchiveInOA,
  reorderArchiveMaterials,
  scaleArchiveToA4,
  syncCaseMaterials,
  toggleCompactArchive,
  uploadArchiveItem,
} from '../../../api'

/**
 * 归档检查清单的数据层：一个只读查询 + 一组写动作。
 *
 * ═══ 为什么写动作不走 `useMutation` ═══
 * admin 那边这排按钮是「点一下 → 等 → 弹结果」的一次性动作（生成文件夹几秒、
 * 同步材料几十秒），没有需要在界面上长期占用状态的东西。用一个 `busy` 槽位
 * 表示「这一项正在跑」比给七个 mutation 各挂 isPending 更好读，也顺便让
 * 同一时间只能跑一件事（和抽屉里「立案 / 担保」的会话槽位同一个口径）。
 *
 * ═══ 写完一律重拉清单 ═══
 * 完成度、`materials`、`compact_archive` 全是后端算的（精简视图下后端会**剔除**
 * 未完成的非模板项，`total_count` 跟着变）。前端本地改状态必然和它漂移，
 * 所以每个写动作成功都 invalidate 同一个 query，不做乐观更新。
 */

/** 清单的 query key：与 `ArchiveConfirmDialog` 的 invalidate 必须是同一个字面量 */
export const archiveChecklistKey = (contractId: number) => ['workbench', 'archive-checklist', contractId] as const

export function useArchiveChecklist(contractId: number, enabled: boolean) {
  return useQuery({
    queryKey: archiveChecklistKey(contractId),
    queryFn: () => getArchiveChecklist(contractId),
    enabled,
    staleTime: 30_000,
  })
}

/**
 * 写动作。
 *
 * `busy` 的取值就是按钮的 key（`'generate'` / `'sync'` / `'a4'` / `'compact'` /
 * `'upload:<code>'` / `'delete:<id>'`）：一个字符串同时做「谁在跑」与「谁禁用」。
 */
export function useArchiveActions(contractId: number) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState<string | null>(null)

  const refresh = () =>
    qc.invalidateQueries({ queryKey: archiveChecklistKey(contractId) })

  /** 统一的「跑一个动作 → 重拉清单 → 报告结果」外壳 */
  async function run(key: string, fn: () => Promise<string>, failText: string) {
    if (busy) return
    setBusy(key)
    try {
      const msg = await fn()
      await refresh()
      if (msg) toast.success(msg, { duration: 6000 })
    } catch (e) {
      toast.error(errMessage(e, failText), { duration: 8000 })
    } finally {
      setBusy(null)
    }
  }

  return {
    busy,
    generateFolder: () =>
      run(
        'generate',
        async () => {
          const r = await generateArchiveFolder(contractId)
          if (!r.success) throw new Error((r.errors ?? []).join('；') || '生成失败')
          const n = r.generated_docs?.length ?? 0
          // 部分失败不能吞：`success=true` 也可能是「生成了 5 份、2 份报错」
          if (r.errors?.length) return `已生成 ${n} 份，另有 ${r.errors.length} 份失败：${r.errors[0]}`
          return `已生成 ${n} 份归档文书`
        },
        '生成归档文件夹失败',
      ),
    syncCaseMaterials: () =>
      run(
        'sync',
        async () => {
          const r = await syncCaseMaterials(contractId)
          return r.message || `同步完成，${r.synced_count} 个文件`
        },
        '同步案件材料失败',
      ),
    scaleToA4: () =>
      run(
        'a4',
        async () => {
          const r = await scaleArchiveToA4(contractId)
          return r.message || `已缩放 ${r.scaled_count} 页`
        },
        'A4 缩放失败',
      ),
    toggleCompact: () =>
      run(
        'compact',
        async () => {
          const r = await toggleCompactArchive(contractId)
          return r.compact_archive ? '已切换为精简视图（只显示已完成与模板项）' : '已显示全部清单项'
        },
        '切换精简视图失败',
      ),
    /** 一个清单项可以一次选多个文件：后端一次只收一个，这里顺序上传 */
    upload: (itemCode: string, files: File[]) =>
      run(
        `upload:${itemCode}`,
        async () => {
          for (const f of files) await uploadArchiveItem(contractId, itemCode, f)
          return `已上传 ${files.length} 个文件`
        },
        '上传失败',
      ),
    remove: (materialId: number) =>
      run(
        `delete:${materialId}`,
        async () => {
          await deleteArchiveMaterial(contractId, materialId)
          return '已删除材料'
        },
        '删除失败',
      ),

    /**
     * 保存某一项内的新顺序（拖拽排序）。
     *
     * **返回布尔值而不是 void**：排序是乐观更新的（先把界面按新顺序画出来，
     * 免得松手一瞬间弹回去），失败时调用方要据此回滚本地顺序。
     * 所以这里既刷新（成功时让服务端顺序落地）也在失败时刷新（拿回真顺序）。
     */
    reorder: async (code: string, ids: number[]): Promise<boolean> => {
      try {
        await reorderArchiveMaterials(contractId, { [code]: ids })
        await refresh()
        return true
      } catch (e) {
        toast.error(errMessage(e, '排序保存失败'))
        await refresh()
        return false
      }
    },

    /** 把材料拖到另一个清单项（admin 的「移动到…」） */
    move: (materialId: number, targetCode: string) =>
      run(
        `move:${materialId}`,
        async () => {
          await moveArchiveMaterial(contractId, materialId, targetCode)
          return '已移动材料'
        },
        '移动失败',
      ),

    /** 清空本项目全部归档材料（不可逆，调用方必须先过确认弹窗） */
    clearAll: () =>
      run(
        'clear-all',
        async () => {
          const r = await clearAllArchiveMaterials(contractId)
          return `已清空 ${r.deleted_count} 份归档材料`
        },
        '清空归档材料失败',
      ),

    /** 从已归档历史里学习分类规则（全局动作，非管理员会被后端拒绝） */
    learnRules: () =>
      run(
        'learn-rules',
        async () => {
          const r = await learnArchiveRules()
          return r.message || `学习完成：新增 ${r.learned} 条、更新 ${r.updated} 条、跳过 ${r.skipped} 条`
        },
        '学习分类规则失败（该动作仅管理员可用）',
      ),

    /** 在服务端浏览器里打开该项目的 OA 归档页（半自动：登录 + 搜案 + 预填小结） */
    openOA: () =>
      run(
        'open-oa',
        async () => {
          const r = await openArchiveInOA(contractId)
          return r.message || '已在服务端浏览器打开 OA 归档页'
        },
        '打开 OA 失败',
      ),
  }
}
