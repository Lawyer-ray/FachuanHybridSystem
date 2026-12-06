/**
 * 证据表单里原生控件的样式。
 *
 * 仓库没有 Select / Label / Field 组件，下拉一律用原生 `<select>`；类名口径照
 * `features/workbench/components/project-edit/BasicFieldsSection.tsx` 的 selectCls，
 * 与那套表单保持同一视觉。字段壳（label + 控件 + hint）在各组件文件里自写。
 */
export const selectCls =
  'h-9 w-full min-w-0 rounded-card border border-input bg-transparent px-2 text-body outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]'
