/**
 * Agent 知识库管理弹窗：统一管理「法律/商业数据库 MCP 源」与「私有文档知识库」。
 *
 * 支持给不同 Agent / Bot 分配不同或相同的知识库：
 * - 内置预设：威科先行、聚法案例、企查查、天眼查、东盟域外法、案件卷宗、合同库
 * - 自定义外部 MCP 源：绑定用户已配置的外部 MCP（如北大法宝 MCP）
 * - 私有文档知识库：上传 PDF/DOCX/TXT/MD 或粘贴法律条文自动切片
 */

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, FileText, Plus, Trash2 } from 'lucide-react'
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

import {
  createKnowledgeBase,
  deleteKnowledgeBase,
  fetchExternalMcpServers,
  fetchKnowledgeBases,
  KBS_QUERY_KEY,
} from '../../kb-api'
import type { KbScope, KbType, KnowledgeBaseOut } from '../../kb-types'
import { KnowledgeBaseDocPane } from './KnowledgeBaseDocPane'

export function KnowledgeBaseDialog({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [activeId, setActiveId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [kbType, setKbType] = useState<KbType>('documents')
  const [scope, setScope] = useState<KbScope>('lawyer')
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [mcpServerId, setMcpServerId] = useState('')
  const [toolPatternsText, setToolPatternsText] = useState('')
  const [providerHint, setProviderHint] = useState('')
  const [sourceInstructions, setSourceInstructions] = useState('')

  const kbsQuery = useQuery({
    queryKey: KBS_QUERY_KEY,
    queryFn: fetchKnowledgeBases,
    enabled: open,
  })
  const mcpQuery = useQuery({
    queryKey: ['agent', 'external-mcp-servers'],
    queryFn: fetchExternalMcpServers,
    enabled: open && creating && kbType === 'mcp_source',
  })

  const kbs = kbsQuery.data ?? []
  const selectedKb: KnowledgeBaseOut | undefined =
    kbs.find((item) => item.kb_id === activeId) ?? kbs[0]

  const createMut = useMutation({
    mutationFn: () =>
      createKnowledgeBase({
        name: name.trim(),
        description: description.trim(),
        kb_type: kbType,
        scope,
        ...(kbType === 'mcp_source'
          ? {
              mcp_server_id: mcpServerId || null,
              tool_patterns: toolPatternsText
                .split(/[,，\n]/)
                .map((x) => x.trim())
                .filter(Boolean),
              provider_hint: providerHint.trim(),
              source_instructions: sourceInstructions.trim(),
            }
          : {}),
      }),
    onSuccess: (created) => {
      toast.success(`已创建知识库「${created.name}」`)
      setCreating(false)
      setName('')
      setDescription('')
      setMcpServerId('')
      setToolPatternsText('')
      setProviderHint('')
      setSourceInstructions('')
      setActiveId(created.kb_id)
      void queryClient.invalidateQueries({ queryKey: KBS_QUERY_KEY })
    },
    onError: (e) => toast.error(errMessage(e, '创建知识库失败')),
  })

  const deleteMut = useMutation({
    mutationFn: (kbId: string) => deleteKnowledgeBase(kbId),
    onSuccess: () => {
      toast.success('已删除知识库')
      setActiveId(null)
      void queryClient.invalidateQueries({ queryKey: KBS_QUERY_KEY })
    },
    onError: (e) => toast.error(errMessage(e, '删除失败')),
  })

  const mcpKbs = kbs.filter((k) => k.kb_type === 'mcp_source')
  const docKbs = kbs.filter((k) => k.kb_type === 'documents')

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogContent className="max-h-[calc(var(--app-vh)*85)] overflow-hidden sm:max-w-[780px]">
        <DialogHeader>
          <DialogTitle>知识库与数据源中心</DialogTitle>
          <DialogDescription>
            既可建立私有文档知识库，也可把威科先行、北大法宝、企查查、天眼查等法律/商业数据库 MCP 源配置给不同 Agent，避免单一数据源一言堂。
          </DialogDescription>
        </DialogHeader>

        <div className="grid max-h-[calc(var(--app-vh)*66)] grid-cols-1 gap-3 overflow-hidden sm:grid-cols-[240px_1fr]">
          {/* 左侧：知识库清单 */}
          <div className="flex min-h-0 flex-col space-y-2 overflow-y-auto border-r border-border pr-2">
            <Button
              type="button"
              size="sm"
              variant={creating ? 'default' : 'outline'}
              onClick={() => setCreating((v) => !v)}
            >
              <Plus className="mr-1 h-3.5 w-3.5" />
              新建知识库 / 数据源
            </Button>

            <div className="space-y-1">
              <div className="text-meta font-medium text-muted-foreground">
                私有文档库（{docKbs.length}）
              </div>
              {docKbs.length === 0 && (
                <p className="px-1 text-meta text-muted-foreground">暂无私有文档库</p>
              )}
              {docKbs.map((item) => (
                <div
                  key={item.kb_id}
                  className={`flex items-center justify-between gap-1 rounded-ctl px-2 py-1.5 text-small ${
                    !creating && selectedKb?.kb_id === item.kb_id
                      ? 'bg-secondary font-medium text-foreground'
                      : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground'
                  }`}
                >
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    onClick={() => {
                      setCreating(false)
                      setActiveId(item.kb_id)
                    }}
                  >
                    <FileText className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">{item.name}</span>
                  </button>
                  {!item.is_builtin && (
                    <button
                      type="button"
                      className="p-0.5 opacity-60 hover:text-destructive hover:opacity-100"
                      title="删除知识库"
                      onClick={() => deleteMut.mutate(item.kb_id)}
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  )}
                </div>
              ))}
            </div>

            <div className="space-y-1 pt-1">
              <div className="text-meta font-medium text-muted-foreground">
                法律与商业数据库 / MCP（{mcpKbs.length}）
              </div>
              {mcpKbs.map((item) => (
                <div
                  key={item.kb_id}
                  className={`flex items-center justify-between gap-1 rounded-ctl px-2 py-1.5 text-small ${
                    !creating && selectedKb?.kb_id === item.kb_id
                      ? 'bg-secondary font-medium text-foreground'
                      : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground'
                  }`}
                >
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    onClick={() => {
                      setCreating(false)
                      setActiveId(item.kb_id)
                    }}
                  >
                    <Database className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">{item.name}</span>
                  </button>
                  {!item.is_builtin && (
                    <button
                      type="button"
                      className="p-0.5 opacity-60 hover:text-destructive hover:opacity-100"
                      title="删除数据源"
                      onClick={() => deleteMut.mutate(item.kb_id)}
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>

          {/* 右侧：新建表单 或 选中详情 */}
          <div className="min-h-0 overflow-y-auto pr-1">
            {creating ? (
              <div className="space-y-3 text-small">
                <div className="flex gap-2">
                  <button
                    type="button"
                    className={`flex-1 rounded-card border px-2.5 py-2 text-left ${
                      kbType === 'documents' ? 'border-foreground bg-secondary/60 font-medium' : 'border-border'
                    }`}
                    onClick={() => setKbType('documents')}
                  >
                    <div>私有文档知识库</div>
                    <div className="text-meta text-muted-foreground">上传 PDF / Word / 法规制度文本</div>
                  </button>
                  <button
                    type="button"
                    className={`flex-1 rounded-card border px-2.5 py-2 text-left ${
                      kbType === 'mcp_source' ? 'border-foreground bg-secondary/60 font-medium' : 'border-border'
                    }`}
                    onClick={() => setKbType('mcp_source')}
                  >
                    <div>外部数据库 / MCP 源</div>
                    <div className="text-meta text-muted-foreground">如北大法宝 MCP / 特定企业查询源</div>
                  </button>
                </div>

                <div className="space-y-1.5">
                  <label className="text-meta font-medium">知识库名称</label>
                  <Input
                    placeholder={kbType === 'documents' ? '例如：建工案件裁判规则库' : '例如：北大法宝（外部 MCP）'}
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-meta font-medium">说明（选填）</label>
                  <Input
                    placeholder="简述适用场景或收录范围"
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                  />
                </div>
                <div className="flex items-center gap-3 text-meta">
                  <span>可见范围：</span>
                  <label className="flex items-center gap-1">
                    <input
                      type="radio"
                      checked={scope === 'lawyer'}
                      onChange={() => setScope('lawyer')}
                    />
                    个人私有
                  </label>
                  <label className="flex items-center gap-1">
                    <input
                      type="radio"
                      checked={scope === 'law_firm'}
                      onChange={() => setScope('law_firm')}
                    />
                    所内共享
                  </label>
                </div>

                {kbType === 'mcp_source' && (
                  <div className="space-y-2.5 rounded-card border border-border bg-secondary/20 p-2.5">
                    <div className="space-y-1">
                      <label className="text-meta font-medium">关联外部 MCP 服务（如北大法宝 / 法信）</label>
                      <select
                        className="h-8 w-full rounded-ctl border border-border bg-background px-2 text-small"
                        value={mcpServerId}
                        onChange={(e) => setMcpServerId(e.target.value)}
                      >
                        <option value="">不关联外部 MCP（仅用下方内置工具模式）</option>
                        {(mcpQuery.data ?? []).map((srv) => (
                          <option key={srv.id} value={srv.id}>
                            {srv.title}（ext_{srv.name}）
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="space-y-1">
                      <label className="text-meta font-medium">工具白名单模式（逗号分隔，选填）</label>
                      <Input
                        placeholder="例如：*pkulaw*, verify_citations 或 search_companies, get_company_risks"
                        value={toolPatternsText}
                        onChange={(e) => setToolPatternsText(e.target.value)}
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-meta font-medium">数据源标识 / Provider 提示（选填）</label>
                      <Input
                        placeholder="例如：pkulaw / qichacha / tianyancha"
                        value={providerHint}
                        onChange={(e) => setProviderHint(e.target.value)}
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-meta font-medium">注入该栏的数据源使用纪律（选填）</label>
                      <textarea
                        className="min-h-14 w-full resize-y rounded-ctl border border-border bg-background p-2 text-small"
                        placeholder="例如：调用检索工具时优先使用北大法宝，并在每条结论后标明案号与法规条款。"
                        value={sourceInstructions}
                        onChange={(e) => setSourceInstructions(e.target.value)}
                      />
                    </div>
                  </div>
                )}

                <div className="flex justify-end gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={() => setCreating(false)}>
                    取消
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={!name.trim() || createMut.isPending}
                    onClick={() => createMut.mutate()}
                  >
                    {createMut.isPending ? '创建中…' : '创建'}
                  </Button>
                </div>
              </div>
            ) : selectedKb ? (
              <KnowledgeBaseDocPane kb={selectedKb} />
            ) : (
              <p className="text-meta text-muted-foreground">请选择或新建一个知识库。</p>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
