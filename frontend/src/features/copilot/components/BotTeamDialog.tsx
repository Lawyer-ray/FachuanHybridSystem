/**
 * Bot 协作编组（前店后厂产线）创建与管理弹窗。
 *
 * 将多个独立配置好「LLM + 知识库 + 角色」的 Bot 编组为可一键套用的产线：
 * - 生产车间：1~5 个并行生产的 Bot（顺序 = 栏序）
 * - 讨论开关：是否建议在生产后开启受控 1 轮交叉质证
 * - 评审车间：0~3 个评审质检 Bot + 评审 Rubric 标准
 */

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Layers, Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import { MAX_ANSWERS } from '../domain'
import { BOT_TEAMS_QUERY_KEY, createBotTeam, deleteBotTeam, fetchBotTeams, type BotTeamOut } from '../team-api'
import { STAGE_ROLE_LABEL, type BotOut } from '../types'

export function BotTeamDialog({
  open,
  onClose,
  bots,
  onApplyTeam,
}: {
  open: boolean
  onClose: () => void
  bots: BotOut[]
  onApplyTeam: (team: BotTeamOut) => void
}) {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [producerIds, setProducerIds] = useState<string[]>([])
  const [reviewerIds, setReviewerIds] = useState<string[]>([])
  const [enableCritique, setEnableCritique] = useState(true)
  const [rubricId, setRubricId] = useState('contract_answer_v1')

  const teamsQuery = useQuery({
    queryKey: BOT_TEAMS_QUERY_KEY,
    queryFn: fetchBotTeams,
    enabled: open,
  })

  const createMut = useMutation({
    mutationFn: () =>
      createBotTeam({
        name: name.trim(),
        description: description.trim(),
        producer_bot_ids: producerIds,
        enable_cross_critique: enableCritique,
        reviewer_bot_ids: reviewerIds,
        rubric_id: rubricId,
      }),
    onSuccess: (created) => {
      toast.success(`已创建前店后厂编组「${created.name}」`)
      setName('')
      setDescription('')
      setProducerIds([])
      setReviewerIds([])
      void queryClient.invalidateQueries({ queryKey: BOT_TEAMS_QUERY_KEY })
      onApplyTeam(created)
      onClose()
    },
    onError: (e) => toast.error(errMessage(e, '创建编组失败')),
  })

  const deleteMut = useMutation({
    mutationFn: (teamId: string) => deleteBotTeam(teamId),
    onSuccess: () => {
      toast.success('已删除编组')
      void queryClient.invalidateQueries({ queryKey: BOT_TEAMS_QUERY_KEY })
    },
    onError: (e) => toast.error(errMessage(e, '删除失败')),
  })

  const toggleId = (list: string[], id: string, limit: number, setter: (v: string[]) => void) => {
    if (list.includes(id)) setter(list.filter((x) => x !== id))
    else if (list.length < limit) setter([...list, id])
  }

  const botName = (id: string) => bots.find((b) => b.bot_id === id)?.name ?? id.slice(0, 8)

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogContent className="max-h-[calc(var(--app-vh)*85)] overflow-y-auto sm:max-w-[640px]">
        <DialogHeader>
          <DialogTitle>前店后厂 · Bot 协作编组</DialogTitle>
          <DialogDescription>
            把不同模型、不同知识库、不同角色的 Bot 打包为可复用产线（生产车间 + 交叉质证 + 评审车间），一键发起同窗多 Agent 协作。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 text-small">
          {/* 已有编组 */}
          {(teamsQuery.data?.length ?? 0) > 0 && (
            <div className="space-y-1.5">
              <div className="text-meta font-medium text-muted-foreground">已保存编组（点击一键套用）</div>
              <div className="space-y-1.5">
                {teamsQuery.data?.map((team) => (
                  <div
                    key={team.team_id}
                    className="flex items-center justify-between gap-2 rounded-card border border-border bg-secondary/30 p-2"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 font-medium text-foreground">
                        <Layers className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{team.name}</span>
                      </div>
                      <div className="truncate text-meta text-muted-foreground">
                        生产：{team.producer_bot_ids.map(botName).join(' + ')}
                        {team.reviewer_bot_ids.length > 0 &&
                          ` ｜ 评审：${team.reviewer_bot_ids.map(botName).join(' + ')}`}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          onApplyTeam(team)
                          onClose()
                        }}
                      >
                        套用
                      </Button>
                      {!team.is_builtin && (
                        <button
                          type="button"
                          className="p-1 text-muted-foreground hover:text-destructive"
                          title="删除编组"
                          onClick={() => deleteMut.mutate(team.team_id)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 新建编组 */}
          <div className="space-y-3 rounded-card border border-border p-3">
            <div className="flex items-center gap-1 font-medium text-foreground">
              <Plus className="h-3.5 w-3.5" />
              新建前店后厂编组
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <Input
                placeholder="编组名（如：合同双库审查·前店后厂）"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <Input
                placeholder="适用场景说明（选填）"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>

            <div className="space-y-1">
              <div className="text-meta font-medium text-foreground">
                ① 生产车间 Bot（选 1~{MAX_ANSWERS} 个，当前 {producerIds.length}）
              </div>
              {bots.length === 0 ? (
                <p className="text-meta text-muted-foreground">请先点击「新建 Bot」创建至少一个专业 Bot。</p>
              ) : (
                <div className="grid max-h-36 grid-cols-1 gap-1 overflow-y-auto sm:grid-cols-2">
                  {bots.map((bot) => {
                    const checked = producerIds.includes(bot.bot_id)
                    return (
                      <label
                        key={bot.bot_id}
                        className={`flex cursor-pointer items-center gap-1.5 rounded-ctl border px-2 py-1 text-meta ${
                          checked ? 'border-foreground bg-secondary/60 text-foreground' : 'border-border'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={!checked && producerIds.length >= MAX_ANSWERS}
                          onChange={() => toggleId(producerIds, bot.bot_id, MAX_ANSWERS, setProducerIds)}
                        />
                        <span className="truncate font-medium">{bot.name}</span>
                        <span className="ml-auto shrink-0 text-micro text-muted-foreground">
                          {bot.model || bot.agent_kind}
                        </span>
                      </label>
                    )
                  })}
                </div>
              )}
            </div>

            <div className="space-y-1">
              <div className="text-meta font-medium text-foreground">
                ② 评审质控车间（选填，不选则用系统默认评审团）
              </div>
              <div className="grid max-h-28 grid-cols-1 gap-1 overflow-y-auto sm:grid-cols-2">
                {bots.map((bot) => {
                  const checked = reviewerIds.includes(bot.bot_id)
                  const roleTag = STAGE_ROLE_LABEL[bot.stage_role ?? 'producer']
                  return (
                    <label
                      key={`rev-${bot.bot_id}`}
                      className={`flex cursor-pointer items-center gap-1.5 rounded-ctl border px-2 py-1 text-meta ${
                        checked ? 'border-foreground bg-secondary/60 text-foreground' : 'border-border'
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={!checked && reviewerIds.length >= 3}
                        onChange={() => toggleId(reviewerIds, bot.bot_id, 3, setReviewerIds)}
                      />
                      <span className="truncate">{bot.name}</span>
                      <span className="ml-auto shrink-0 text-micro text-muted-foreground">{roleTag}</span>
                    </label>
                  )
                })}
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-meta">
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={enableCritique}
                  onChange={(e) => setEnableCritique(e.target.checked)}
                />
                生产后推荐开启「受控 1 轮交叉质证」
              </label>
              <select
                className="h-7 rounded-ctl border border-border bg-background px-2 text-meta"
                value={rubricId}
                onChange={(e) => setRubricId(e.target.value)}
              >
                <option value="contract_answer_v1">标准 Rubric：合同与法律风险审查（7 项）</option>
              </select>
            </div>

            <div className="flex justify-end">
              <Button
                type="button"
                size="sm"
                disabled={!name.trim() || producerIds.length === 0 || createMut.isPending}
                onClick={() => createMut.mutate()}
              >
                {createMut.isPending ? '保存中…' : '保存并套用编组'}
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
