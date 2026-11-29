// @vitest-environment jsdom
/**
 * 技能 API 的**归一化**与**路径编码**。
 *
 * 两件事都能静默出错：
 * ① 归一化是「服务端字段缺省」的唯一降级点。旧后端缺十几条字段，各组件自己补默认值
 *    必然互相打架（同一个技能一处显示「可编辑」、一处显示灰的），所以默认值只能在这里定。
 *    `can_promote` / `promotable_scopes` 是**刻意不补**的两条：缺省的含义是「服务端没表态」，
 *    界面该做的是不出提升入口，而不是猜一个 true。
 * ② `key` 必须 `encodeURIComponent`：内置 key 含 `:`（`builtin:web-research`），个人 key 含
 *    `skill:<uuid>`，原样拼进路径会被 URL 解析吃掉。
 */
import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    method: string
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  let payload: unknown = {}
  const rec = (method: string) => (path: string, opts?: Record<string, unknown>) => {
    calls.push({ method, path, opts })
    return { json: async () => payload }
  }
  return {
    calls,
    fake: { get: rec('get'), post: rec('post'), patch: rec('patch'), put: rec('put'), delete: rec('delete') },
    setPayload: (v: unknown) => {
      payload = v
    },
  }
})

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: h.fake,
}))

import {
  archiveAgentSkill,
  createAgentSkill,
  deleteAgentSkill,
  duplicateAgentSkill,
  fetchAgentSkill,
  fetchAgentSkillContent,
  fetchAgentSkillQuota,
  fetchAgentSkills,
  normalizeAgentSkill,
  normalizeAgentSkillQuota,
  restoreAgentSkill,
  setAgentSkillEnabled,
  skillPath,
  updateAgentSkill,
  validateAgentSkill,
} from './skill-api'

const last = () => h.calls[h.calls.length - 1]!
const WIRE = { key: 'skill:1', name: 'web-research', title: '网络检索', description: '检索公开网页' }

describe('skillPath：key 里的冒号必须编码', () => {
  it('内置 / 个人 key 都带冒号，原样拼进路径会错位', () => {
    expect(skillPath('builtin:web-research')).toBe('agent/skills/builtin%3Aweb-research')
    expect(skillPath('skill:9f1c')).toBe('agent/skills/skill%3A9f1c')
  })

  it('suffix 拼在编码之后（PATCH 也走同一条路径）', () => {
    expect(skillPath('skill:9f1c', '/submit')).toBe('agent/skills/skill%3A9f1c/submit')
  })
})

describe('normalizeAgentSkill：缺省字段的唯一降级点', () => {
  it('旧后端只给五个必填字段时，补出可渲染的默认值', () => {
    const out = normalizeAgentSkill(WIRE as never)
    expect(out).toMatchObject({
      enabled: true,
      editable: false,
      version: 0,
      status: 'active',
      review_status: 'none',
      review_note: '',
      published_version: 0,
      has_unpublished_changes: false,
      effective: true,
      can_edit: false,
      can_submit: false,
      can_review: false,
      can_archive: false,
      can_restore: false,
    })
  })

  it('can_promote / promotable_scopes 刻意不补默认值（缺省=服务端没表态）', () => {
    const out = normalizeAgentSkill(WIRE as never)
    expect(out.can_promote).toBeUndefined()
    expect(out.promotable_scopes).toBeUndefined()
  })

  it('scope 决定级联权重；显式给的 weight 优先', () => {
    expect(normalizeAgentSkill({ ...WIRE, scope: 'law_firm' } as never).scope_weight).toBe(2)
    expect(normalizeAgentSkill({ ...WIRE, scope: 'lawyer', scope_weight: 9 } as never).scope_weight).toBe(9)
  })

  it('未知 scope 字符串当缺省处理（不让服务端新枚举把界面搞崩）', () => {
    const out = normalizeAgentSkill({ ...WIRE, scope: 'galaxy' } as never)
    expect(['builtin', 'lawyer', 'team', 'law_firm']).toContain(out.scope)
  })

  it('published_version 缺省时回落到当前 version（不是 0）', () => {
    expect(normalizeAgentSkill({ ...WIRE, version: 4 } as never).published_version).toBe(4)
  })

  it('shadowed 列表里的坏条目被丢掉，好的保留', () => {
    const out = normalizeAgentSkill({
      ...WIRE,
      // 缺 key 的条目无法定位具体技能，直接丢弃；未知 scope 回落 lawyer；null 也算坏条目
      shadowed: [{ key: 'team:1', scope: 'team' }, { key: 'x:1', scope: 'galaxy' }, { scope: 'team' }, null],
    } as never)
    expect(out.shadowed).toHaveLength(2)
    expect(out.shadowed[0]).toMatchObject({ key: 'team:1', scope: 'team' })
    expect(out.shadowed[1]).toMatchObject({ key: 'x:1', scope: 'lawyer' })
  })
})

describe('normalizeAgentSkillQuota：旧后端只有 max/used', () => {
  it('补出个人层的 by_scope，共享层上限留 0（= 服务端没说）', () => {
    const out = normalizeAgentSkillQuota({ max_skills: 20, used: 3 } as never)
    expect(out.max_skills).toBe(20)
    expect(out.used).toBe(3)
    expect(out.by_scope).toMatchObject({ lawyer: 3 })
    expect(out.max_by_scope).toMatchObject({ lawyer: 20, team: 0, law_firm: 0 })
  })
})

describe('读端点', () => {
  it('清单：不传 scope 时不带 query；传具体 scope 才带；传 all 也不带', async () => {
    h.setPayload({ skills: [WIRE] })
    await expect(fetchAgentSkills()).resolves.toMatchObject({ skills: [expect.objectContaining({ key: 'skill:1' })] })
    expect(last()).toMatchObject({ path: 'agent/skills' })

    await fetchAgentSkills('law_firm')
    expect(last()).toMatchObject({ path: 'agent/skills?scope=law_firm' })

    await fetchAgentSkills('all')
    expect(last()).toMatchObject({ path: 'agent/skills' })
  })

  it('清单里 skills 缺省时回空数组', async () => {
    h.setPayload({})
    await expect(fetchAgentSkills()).resolves.toEqual({ skills: [] })
  })

  it('详情把 body 补成空串（编辑器不该看到 undefined）', async () => {
    h.setPayload(WIRE)
    await expect(fetchAgentSkill('skill:1')).resolves.toMatchObject({ key: 'skill:1', body: '' })
  })

  it('配额 / 运行时正文（start 按字节翻页）', async () => {
    h.setPayload({ max_skills: 5, used: 1 })
    await expect(fetchAgentSkillQuota()).resolves.toMatchObject({ max_skills: 5 })
    expect(last()).toMatchObject({ path: 'agent/skills/quota' })

    h.setPayload({ content: '正文' })
    await fetchAgentSkillContent('skill:1', 128)
    expect(last()).toMatchObject({ path: 'agent/skills/resolve/skill%3A1/content?start=128' })
  })
})

describe('写动作：路径、方法、返回值都过归一化', () => {
  it('新建 / 更新 / 删除', async () => {
    h.setPayload(WIRE)
    await expect(createAgentSkill({ name: 'x' } as never)).resolves.toMatchObject({ key: 'skill:1', enabled: true })
    expect(last()).toMatchObject({ method: 'post', path: 'agent/skills' })

    await updateAgentSkill('skill:1', { title: '新标题' } as never)
    expect(last()).toMatchObject({ method: 'put', path: 'agent/skills/skill%3A1' })

    await deleteAgentSkill('skill:1')
    expect(last()).toMatchObject({ method: 'delete', path: 'agent/skills/skill%3A1' })
  })

  it('校验 / 复制 / 启停 / 归档 / 恢复', async () => {
    h.setPayload({ valid: true })
    await validateAgentSkill({ name: 'x' } as never)
    expect(last()).toMatchObject({ method: 'post', path: 'agent/skills/validate' })

    h.setPayload(WIRE)
    await duplicateAgentSkill('skill:1')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/skills/skill%3A1/duplicate' })

    // 启停是 PATCH 本体（个人改本体 / 共享只写本人偏好，后端自己分）
    await setAgentSkillEnabled('skill:1', false)
    expect(last()).toMatchObject({ method: 'patch', path: 'agent/skills/skill%3A1' })
    expect((last().opts as { json: unknown }).json).toEqual({ enabled: false })

    await archiveAgentSkill('skill:1')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/skills/skill%3A1/archive' })

    await restoreAgentSkill('skill:1')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/skills/skill%3A1/restore' })
  })
})
