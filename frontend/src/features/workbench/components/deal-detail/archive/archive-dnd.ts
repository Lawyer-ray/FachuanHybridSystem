import { createContext, useContext, type Dispatch } from 'react'

import type { ArchiveMaterial } from '../../../api'

/**
 * 归档清单的拖拽模型（**同一套手势干两件事**，与 admin 一致）：
 *
 * | 手势 | 结果 | 后端 |
 * | --- | --- | --- |
 * | 拖到**同一项**内的某个位置 | 子项排序 | `POST /archive/reorder` |
 * | 拖到**另一项**上 | 把材料移动过去 | `POST /archive/materials/{id}/move` |
 * | 拖到某一项的空白处 | 追加到该项末尾 | 同上或 reorder |
 *
 * ═══ 为什么用 `useReducer` ═══
 * 拖拽状态是**一次手势的多段生命周期**（start → over… → drop/end），三处状态
 * （谁在被拖、落在哪个 code、落在第几位）必须原子地一起变：分成三个 `useState`
 * 时，`onDragOver` 高频触发会让三次 setState 各自渲染一次，中途出现「已经落在
 * B 项、但 dragging 还是 A」的幽灵帧。reducer 一次只产出一个新状态。
 *
 * ═══ 为什么状态放 Context ═══
 * 材料行在第 3 层（Panel → ItemRow → MaterialRow），三处都要发事件，逐层透传
 * 6 个回调比一个 context 更难维护。
 *
 * ═══ 用的是原生 HTML5 DnD 事件 + React 受控状态 ═══
 * 没有 `document.querySelector`、没有手动 `appendChild`、没有第三方拖拽库：
 * 落点全在 React 状态里（`target.code/index`），DOM 只负责报告「有人从这拖、有人悬在这」。
 *
 * ⚠️ 这个文件**不导出组件**（Provider 在 `ArchiveDnd.tsx`）：react-refresh 要求
 * 「一个文件要么只导出组件、要么只导出非组件」，混在一起会让热更新整棵子树重挂。
 */

/** 正在被拖的材料 */
export interface ArchiveDragging {
  materialId: number
  fromCode: string
}

/** 落点：`index === -1` 表示「追加到该项末尾」（拖到清单项空白处/另一项上） */
export interface ArchiveDropTarget {
  code: string
  index: number
}

export interface ArchiveDndState {
  dragging: ArchiveDragging | null
  target: ArchiveDropTarget | null
}

export type ArchiveDndAction =
  | { type: 'start'; dragging: ArchiveDragging }
  | { type: 'over'; target: ArchiveDropTarget }
  | { type: 'end' }

export const INITIAL_ARCHIVE_DND: ArchiveDndState = { dragging: null, target: null }

export function archiveDndReducer(state: ArchiveDndState, action: ArchiveDndAction): ArchiveDndState {
  switch (action.type) {
    case 'start':
      return { dragging: action.dragging, target: null }
    case 'over':
      // 同一落点重复事件不产生新状态：dragOver 每秒几十次，别让整棵树跟着重渲染
      if (state.target?.code === action.target.code && state.target.index === action.target.index) return state
      return { ...state, target: action.target }
    case 'end':
      return INITIAL_ARCHIVE_DND
    default:
      return state
  }
}

export interface ArchiveDndApi {
  state: ArchiveDndState
  start: (dragging: ArchiveDragging) => void
  over: (target: ArchiveDropTarget) => void
  end: () => void
  /** 结算这次手势：调父级的 onDrop，然后清空状态 */
  commit: () => void
}

export const ArchiveDndContext = createContext<ArchiveDndApi | null>(null)

/** 供 Provider 内部构造 api（dispatch 与最新 state 一起交给它） */
export function buildDndApi(
  state: ArchiveDndState,
  dispatch: Dispatch<ArchiveDndAction>,
  onDrop: (dragging: ArchiveDragging, target: ArchiveDropTarget) => void,
): ArchiveDndApi {
  return {
    state,
    start: (dragging) => dispatch({ type: 'start', dragging }),
    over: (target) => dispatch({ type: 'over', target }),
    end: () => dispatch({ type: 'end' }),
    commit: () => {
      const { dragging, target } = state
      dispatch({ type: 'end' })
      if (dragging && target) onDrop(dragging, target)
    },
  }
}

export function useArchiveDnd(): ArchiveDndApi {
  const api = useContext(ArchiveDndContext)
  if (!api) throw new Error('useArchiveDnd 必须在 <ArchiveDndProvider> 内使用')
  return api
}

/**
 * 材料行的拖拽 props。
 *
 * `dataTransfer.setData` 必须调用：Firefox 不设置数据就不触发拖动；同时它让
 * 浏览器知道这是「可拖文本」，有原生的拖影。真正用的 id 走 React 状态，
 * 不从 dataTransfer 读（Safari 在 dragover 阶段拿不到 data）。
 */
export function dragPropsFor(api: ArchiveDndApi, material: ArchiveMaterial, code: string, index: number) {
  return {
    draggable: true,
    onDragStart: (e: React.DragEvent) => {
      e.dataTransfer?.setData('text/plain', String(material.id))
      if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move'
      api.start({ materialId: material.id, fromCode: code })
    },
    onDragEnd: () => api.end(),
    onDragOver: (e: React.DragEvent) => {
      if (!api.state.dragging) return
      e.preventDefault()
      e.stopPropagation() // 别让外层清单项把它覆盖成「追加到末尾」
      api.over({ code, index })
    },
  }
}

/** 清单项（整行）的落点 props：拖到这一项上 = 移动过来 / 追加到末尾 */
export function dropzonePropsFor(api: ArchiveDndApi, code: string) {
  return {
    onDragOver: (e: React.DragEvent) => {
      if (!api.state.dragging) return
      e.preventDefault()
      api.over({ code, index: -1 })
    },
    onDrop: (e: React.DragEvent) => {
      e.preventDefault()
      api.commit()
    },
  }
}
