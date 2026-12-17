import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import {
  applyArchive,
  clearAllArchiveMaterials,
  deleteArchiveMaterial,
  generateArchiveFolder,
  getArchiveChecklist,
  getArchiveSession,
  learnArchiveRules,
  moveArchiveMaterial,
  openArchiveInOA,
  reorderArchiveMaterials,
  detectSupervisionCard,
  exportArchiveRulesCode,
  generateArchiveItemDoc,
  generateWorkLogContent,
  getArchiveProducts,
  resetAndResyncCaseMaterials,
  scaleArchiveToA4,
  syncCaseMaterials,
  toggleCompactArchive,
  uploadArchiveItem,
  type OAArchiveSession,
} from '../../../api'
import { readArchiveProducts, type ArchiveArtifacts } from './archive-artifacts'
import { useArchiveA4Report, archiveA4Key } from './use-a4-report'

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

/**
 * 「盘上已生成的归档产物」的 query key。
 *
 * 单独一条 query，不塞进清单回包：清单是**材料准入判定**（服务器每次都要算完成度），
 * 产物是**读盘列目录**（毫秒级、30s 内不需要重读）。两件事的频率与代价差一个数量级，
 * 合在一起会让每次清单刷新都多扫一遍归档文件夹。
 */
export const archiveProductsKey = (contractId: number) => ['workbench', 'archive-products', contractId] as const

/**
 * OA 提交会话的轮询节奏：2s 一拍、450 拍 = 15 分钟封顶
 * （开页面 → 搜案 → 传附件是分钟级动作）。
 */
const OA_POLL_MS = 2000
const OA_MAX_POLLS = 450
/** 连续查询失败宽限：网络抖一下不当场判死 */
const OA_MAX_QUERY_ERRORS = 10
/** 终态：`ArchiveSessionStatus` 里除 pending / in_progress 之外的三个 */
const OA_TERMINAL_STATUS = new Set(['completed', 'failed', 'cancelled'])

export type ArchiveOAPhase = 'idle' | 'submitting' | 'running' | 'done' | 'timeout'

/** 「提交归档到 OA」这一段自己的相位。**不占 `busy` 槽位**：它可能跑十几分钟 */
export interface ArchiveOASubmitState {
  phase: ArchiveOAPhase
  /** 最近一次会话快照（后端原样返回，前端不改语义） */
  session: OAArchiveSession | null
  /** 会话状态字符串（pending / in_progress / completed / failed / cancelled） */
  status: string
  /** 提交本身失败（连会话都没建出来）的文案 */
  error: string | null
  /** 已轮询次数：给「还在跑」一个进度感 */
  ticks: number
}

function oaIdle(): ArchiveOASubmitState {
  return { phase: 'idle', session: null, status: '', error: null, ticks: 0 }
}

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
  /**
   * 盘上**已经生成**的产物（工作台一打开就读）：目录、最终卷宗、页数、生成时间。
   *
   * 以前这里只放「本次生成」的状态，刷新一次就退回「还没有生成归档文件夹」——
   * 而盘上的 `5-Final` 明明在，用户想核对完整卷宗就得先白跑一遍生成。
   * 现在的真相源是这条 query，生成完只需 invalidate 它。
   */
  const products = useQuery({
    queryKey: archiveProductsKey(contractId),
    queryFn: () => getArchiveProducts(contractId),
    staleTime: 30_000,
  })
  const { report: a4Report, pending: a4Pending, byMaterialId: a4ByMaterialId } = useArchiveA4Report(contractId)
  /** 本次生成的「不完整」警告：盘上读不出「谁没并进卷宗」，只能由生成动作带来 */
  const [generateWarnings, setGenerateWarnings] = useState<string[]>([])
  const [oa, setOa] = useState<ArchiveOASubmitState>(oaIdle)
  /** 组件卸载后不再往状态里写（OA 轮询能跑几分钟，期间用户完全可能关掉抽屉） */
  const alive = useRef(true)
  const contractRef = useRef(contractId) // 当前合同 id 快照：在飞请求 / 轮询醒来后据此判断是否还属于当前项目
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  // 同路由切项目组件不重挂：上一项目的警告 / OA 会话 / busy 槽位不许留在新项目上（在飞请求 / 轮询同样认这个 id）
  useEffect(() => {
    contractRef.current = contractId
    setGenerateWarnings([])
    setOa(oaIdle())
    setBusy(null)
  }, [contractId])

  /** 写完一律重拉：清单（完成度）+ 产物（目录/整卷）。invalidate 会等活跃查询重取完才 resolve */
  const refresh = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: archiveChecklistKey(contractId) }),
      qc.invalidateQueries({ queryKey: archiveProductsKey(contractId) }),
      // 体检跟着写动作走：上传/同步/删除/生成都会改变「哪份不是 A4」
      qc.invalidateQueries({ queryKey: archiveA4Key(contractId) }),
    ])
  }

  /**
   * 界面拿到的产物 = 盘上状态 + 本次生成的警告。
   *
   * 为什么以盘上状态为准而不是以回包为准：回包只描述**这一次**，而界面要回答的是
   * 「现在归档文件夹里有什么」（重开工作台、换一台机器、别人生成过，都得对得上）。
   */
  const artifacts = useMemo<ArchiveArtifacts | null>(() => {
    if (!products.data) return null
    const onDisk = readArchiveProducts(products.data)
    return generateWarnings.length > 0 ? { ...onDisk, warnings: generateWarnings } : onDisk
  }, [products.data, generateWarnings])

  /** 统一的「跑一个动作 → 重拉清单 → 报告结果」外壳 */
  async function run(key: string, fn: () => Promise<string>, failText: string) {
    if (busy) {
      toast.error('上一个操作还在进行中，请稍候再试')
      return
    }
    const owner = contractId
    setBusy(key)
    try {
      const msg = await fn()
      if (contractRef.current !== owner) return
      await refresh()
      if (msg) toast.success(msg, { duration: 6000 })
    } catch (e) {
      if (contractRef.current !== owner) return
      // 失败也可能是部分落盘（多文件上传中途失败 / 生成部分失败）：重拉一次才对得上界面
      void refresh().catch(() => {})
      toast.error(errMessage(e, failText), { duration: 8000 })
    } finally {
      if (contractRef.current === owner) setBusy(null)
    }
  }

  return {
    busy,
    generateFolder: () =>
      run(
        'generate',
        async () => {
          const owner = contractId
          // 上一次的警告不能粘到这一次：生成失败时盘上可能还是旧的整卷
          setGenerateWarnings([])
          const r = await generateArchiveFolder(contractId)
          // 警告（「生成了但不完整」）要从回包抄进状态：盘上只看得见「有什么」
          if (contractRef.current === owner) setGenerateWarnings(r.warnings ?? [])
          if (!r.success) throw new Error((r.errors ?? []).join('；') || '生成失败')
          const n = r.generated_docs?.length ?? 0
          // 自动转 A4 是顺手做的，不抢警告的位置：只在「一路成功」的口径后面带一句
          const a4 = r.a4_normalized_pages ?? 0
          const a4Note = a4 > 0 ? `，A4 规范化 ${a4} 页` : ''
          // 部分失败不能吞：`success=true` 也可能是「生成了 5 份、2 份报错」
          if (r.errors?.length) return `已生成 ${n} 份，另有 ${r.errors.length} 份失败：${r.errors[0]}`
          // 「生成了但不完整」同样不能吞：案卷材料缺文件时卷宗是残的
          if (r.warnings?.length) return `已生成 ${n} 份，但卷宗不完整：${r.warnings[0]}`
          return `已生成 ${n} 份归档文书${a4Note}`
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
    /** 单项生成：某一模板项单独重出一份（整批「生成归档文件夹」之外的粒度） */
    generateItem: (itemCode: string, itemName: string) =>
      run(
        `generate:${itemCode}`,
        async () => {
          const r = await generateArchiveItemDoc(contractId, itemCode)
          if (!r.success) throw new Error(r.error || '生成失败')
          return `已重新生成「${itemName}」`
        },
        '生成归档文书失败',
      ),
    /**
     * 生成「律师办案工作日记」正文（落成替换词覆盖）。
     * 后端只允许常法顾问合同，前置条件不满足时给 400 原话，这里直接上屏。
     */
    generateWorkLog: () =>
      run(
        'work-log',
        async () => {
          const r = await generateWorkLogContent(contractId)
          return r.is_real ? '已用本案真实日志生成工作日记内容' : '已按服务期生成工作日记内容'
        },
        '生成工作日记内容失败',
      ),
    /** 把学到的分类规则导出成数据文件（全局动作，仅管理员） */
    exportRules: () =>
      run(
        'export-rules',
        async () => {
          const r = await exportArchiveRulesCode()
          return r.message || `已导出 ${r.rule_count} 条规则`
        },
        '导出分类规则失败',
      ),
    /** 重置并重新同步：清掉按案件材料同步的旧条目后整批重建 */
    resetResync: () =>
      run(
        'reset-resync',
        async () => {
          const r = await resetAndResyncCaseMaterials(contractId)
          return r.message || `重置并重新同步完成，${r.synced_count} 个文件`
        },
        '重置并重新同步失败',
      ),
    /** 监督卡检测：认出合同 PDF 末页那张卡并归入必填项 */
    detectSupervisionCard: () =>
      run(
        'detect-card',
        async () => {
          const r = await detectSupervisionCard(contractId)
          if (!r.found) throw new Error(r.error || '没在合同文件里找到办案质量监督卡')
          return r.page_number ? `已识别监督卡（第 ${r.page_number} 页）` : '已识别监督卡'
        },
        '监督卡检测失败',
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

    /** 生成出来的东西（目录 / Final PDF / 产物名 / 部分失败）：界面常驻展示，不只 toast */
    artifacts,
    /** 产物还在读盘：界面别把「还没读到」说成「还没生成」 */
    productsPending: products.isPending,
    /** A4 体检结果（null = 还没读到 / 整体失败） */
    a4Report,
    a4Pending,
    /** 按材料 id 查「这份不是 A4」：清单行用它挂小签 */
    a4ByMaterialId,

    /** 「提交归档到 OA」的相位与最近会话快照 */
    oa,

    /**
     * 把「5-Final案卷材料」提交到律所 OA 的案件业务卷宗（全自动，不弹浏览器）。
     *
     * 只传 **Final PDF 一个文件**：OA 归档上传的目标就是最终卷宗
     * （与 `open_oa_page` 的后端注释同口径：
     * `oa_filing/services/script_executor_service.py` 的「附带其路径…自动上传到案件业务卷宗」）。
     * 4-案卷材料 与 1-3 号文书都已经合并进 Final，重复传会让 OA 收到一堆散件。
     *
     * 失败分两层：① 提交本身失败（反查不到合同 / 无权 / 没凭证）→ `oa.error`；
     * ② 会话跑成 failed / cancelled → `oa.status` + `session.error_message`，原样展示。
     */
    submitToOA: async () => {
      const owner = contractId
      const finalPath = artifacts?.finalPdfPath
      if (!finalPath) return
      if (oa.phase === 'submitting' || oa.phase === 'running') return
      setOa({ ...oaIdle(), phase: 'submitting' })

      let sessionId: number | null
      try {
        const s = await applyArchive([finalPath])
        if (!alive.current || contractRef.current !== owner) return
        sessionId = s.id ?? null
        if (sessionId == null) {
          // 后端没给会话：不假装成功，把它的状态原样落进 done
          setOa({ ...oaIdle(), phase: 'done', session: s, status: s.status ?? '' })
          return
        }
        setOa({ ...oaIdle(), phase: 'running', session: s, status: s.status ?? '' })
      } catch (e) {
        if (!alive.current || contractRef.current !== owner) return
        setOa({ ...oaIdle(), phase: 'done', error: errMessage(e, '提交归档到 OA 失败') })
        return
      }

      let errors = 0
      for (let i = 0; i < OA_MAX_POLLS; i++) {
        await new Promise((r) => setTimeout(r, OA_POLL_MS))
        if (!alive.current || contractRef.current !== owner) return
        try {
          const s = await getArchiveSession(sessionId)
          if (!alive.current || contractRef.current !== owner) return
          errors = 0
          setOa((prev) => ({ ...prev, session: s, status: s.status ?? '', ticks: i + 1 }))
          if (OA_TERMINAL_STATUS.has((s.status ?? '').toLowerCase())) {
            setOa((prev) => ({ ...prev, phase: 'done' }))
            return
          }
        } catch (e) {
          errors += 1
          if (errors >= OA_MAX_QUERY_ERRORS) {
            if (!alive.current || contractRef.current !== owner) return
            setOa((prev) => ({ ...prev, phase: 'done', error: errMessage(e, '归档会话查询失败') }))
            return
          }
        }
      }
      if (!alive.current || contractRef.current !== owner) return
      setOa((prev) => ({ ...prev, phase: 'timeout' }))
    },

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
