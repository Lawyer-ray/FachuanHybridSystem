import type { ProjectFixture } from './types'

/** 演示里的「现在」：只用时分，避免观众把演示时间当成真实时间轴 */
export function nowHm(): string {
  const d = new Date()
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/** 当前幕 → 左侧步骤条的三态（纯函数，便于单测/复查） */
export function stageStepsFor(project: ProjectFixture, beat: number): ProjectFixture['stageSteps'] {
  const current = beat <= 1 ? 2 : beat <= 4 ? 3 : beat <= 8 ? 4 : 5
  return project.stageSteps.map((s, i) => ({
    ...s,
    state: i < current ? 'done' : i === current ? 'current' : 'todo',
  }))
}
