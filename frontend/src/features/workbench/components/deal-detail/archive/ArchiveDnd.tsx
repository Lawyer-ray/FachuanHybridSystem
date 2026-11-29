import { useMemo, useReducer, type ReactNode } from 'react'

import {
  ArchiveDndContext,
  archiveDndReducer,
  buildDndApi,
  INITIAL_ARCHIVE_DND,
  type ArchiveDragging,
  type ArchiveDropTarget,
} from './archive-dnd'

/**
 * 拖拽状态的外壳：只做一件事 —— 把 reducer 的输出包成 Context 给整棵清单用。
 *
 * 模型、reducer、事件 props 的构造全在 `archive-dnd.ts`（那边有详细取舍说明）；
 * 这里之所以单独一个文件，是因为 react-refresh 要求「组件文件只导出组件」——
 * 混着导出 hooks 与工具函数会让 HMR 每次改动都整棵子树重挂（拖拽中丢状态）。
 */
export function ArchiveDndProvider({
  onDrop,
  children,
}: {
  /** 真正落库的动作由持有数据的一层决定（它才知道当前顺序与要调的接口） */
  onDrop: (dragging: ArchiveDragging, target: ArchiveDropTarget) => void
  children: ReactNode
}) {
  const [state, dispatch] = useReducer(archiveDndReducer, INITIAL_ARCHIVE_DND)
  const api = useMemo(() => buildDndApi(state, dispatch, onDrop), [state, onDrop])

  return <ArchiveDndContext.Provider value={api}>{children}</ArchiveDndContext.Provider>
}
