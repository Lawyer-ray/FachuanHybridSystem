/**
 * 知识库详情面板：私有文档库支持上传/粘贴文档与即时检索测试；
 * 外部数据库 / MCP 源展示绑定工具白名单与数据源路由指令。
 */

import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, FileText, Search, Trash2, Upload } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { errMessage } from '@/lib/errors'

import {
  addKnowledgeTextDocument,
  deleteKnowledgeDocument,
  fetchKnowledgeDocuments,
  KBS_QUERY_KEY,
  searchKnowledgeBases,
  uploadKnowledgeDocument,
} from '../../kb-api'
import type { KnowledgeBaseOut, KnowledgeSnippetOut } from '../../kb-types'

export function KnowledgeBaseDocPane({ kb }: { kb: KnowledgeBaseOut }) {
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [searchQuery, setSearchQuery] = useState('')
  const [hits, setHits] = useState<KnowledgeSnippetOut[] | null>(null)
  const [searching, setSearching] = useState(false)

  const docsQuery = useQuery({
    queryKey: ['agent', 'kb-docs', kb.kb_id],
    queryFn: () => fetchKnowledgeDocuments(kb.kb_id),
    enabled: kb.kb_type === 'documents',
  })

  const refreshAll = () => {
    void queryClient.invalidateQueries({ queryKey: ['agent', 'kb-docs', kb.kb_id] })
    void queryClient.invalidateQueries({ queryKey: KBS_QUERY_KEY })
  }

  const addTextMut = useMutation({
    mutationFn: () => addKnowledgeTextDocument(kb.kb_id, { title: title.trim(), content: content.trim() }),
    onSuccess: () => {
      setTitle('')
      setContent('')
      toast.success('已写入知识库并完成切片')
      refreshAll()
    },
    onError: (e) => toast.error(errMessage(e, '添加文档失败')),
  })

  const uploadMut = useMutation({
    mutationFn: (file: File) => uploadKnowledgeDocument(kb.kb_id, file),
    onSuccess: (doc) => {
      toast.success(`已解析《${doc.title}》（${doc.chunk_count} 个切片）`)
      refreshAll()
    },
    onError: (e) => toast.error(errMessage(e, '上传解析失败')),
  })

  const deleteDocMut = useMutation({
    mutationFn: (docId: string) => deleteKnowledgeDocument(kb.kb_id, docId),
    onSuccess: () => {
      toast.success('已删除文档')
      refreshAll()
    },
    onError: (e) => toast.error(errMessage(e, '删除失败')),
  })

  const runSearch = async () => {
    if (!searchQuery.trim()) return
    setSearching(true)
    try {
      const result = await searchKnowledgeBases({ kb_ids: [kb.kb_id], query: searchQuery.trim(), top_k: 4 })
      setHits(result)
    } catch (e) {
      toast.error(errMessage(e, '检索测试失败'))
    } finally {
      setSearching(false)
    }
  }

  if (kb.kb_type === 'mcp_source') {
    return (
      <div className="space-y-3 text-small">
        <div className="flex items-center gap-2">
          <Database className="h-4 w-4 text-muted-foreground" />
          <h4 className="font-medium text-foreground">{kb.name}</h4>
          {kb.provider_hint && (
            <span className="rounded-ctl border border-border bg-secondary px-1.5 py-0.5 text-meta text-muted-foreground">
              {kb.provider_hint}
            </span>
          )}
        </div>
        {kb.description && <p className="text-meta text-muted-foreground">{kb.description}</p>}
        {kb.mcp_server_title && (
          <div className="rounded-ctl border border-border bg-secondary/40 p-2 text-meta">
            关联外部 MCP 服务：<span className="font-medium text-foreground">{kb.mcp_server_title}</span>
          </div>
        )}
        {kb.tool_patterns.length > 0 && (
          <div className="space-y-1">
            <div className="text-meta font-medium text-muted-foreground">运行时工具白名单</div>
            <div className="flex flex-wrap gap-1">
              {kb.tool_patterns.map((pat) => (
                <code
                  key={pat}
                  className="rounded-ctl border border-border bg-background px-1.5 py-0.5 text-micro text-foreground"
                >
                  {pat}
                </code>
              ))}
            </div>
          </div>
        )}
        {kb.source_instructions && (
          <div className="space-y-1">
            <div className="text-meta font-medium text-muted-foreground">注入 Agent 的数据源纪律</div>
            <p className="rounded-ctl border border-border bg-secondary/30 p-2 text-meta leading-relaxed text-foreground">
              {kb.source_instructions}
            </p>
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="space-y-3 text-small">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
          <h4 className="truncate font-medium text-foreground">{kb.name}</h4>
          <span className="text-meta text-muted-foreground">
            {kb.document_count} 篇 · {kb.chunk_count} 切片
          </span>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={uploadMut.isPending}
          onClick={() => fileRef.current?.click()}
        >
          <Upload className="mr-1 h-3.5 w-3.5" />
          {uploadMut.isPending ? '解析中…' : '上传文件'}
        </Button>
        <input
          ref={fileRef}
          type="file"
          accept=".pdf,.docx,.txt,.md,.markdown"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) uploadMut.mutate(file)
            e.target.value = ''
          }}
        />
      </div>

      {/* 直接粘贴法条/案例/制度文本 */}
      <div className="space-y-1.5 rounded-card border border-border bg-secondary/20 p-2.5">
        <div className="text-meta font-medium text-foreground">粘贴法条 / 判例 / 内部规则</div>
        <Input
          placeholder="文档标题（例如：公司法司法解释五 · 核心条款）"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <textarea
          className="min-h-16 w-full resize-y rounded-ctl border border-border bg-background p-2 text-small"
          placeholder="粘贴正文，提交后自动切片建索引（支持 TXT / MD / PDF / DOCX 上传）"
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <div className="flex justify-end">
          <Button
            type="button"
            size="sm"
            disabled={!title.trim() || !content.trim() || addTextMut.isPending}
            onClick={() => addTextMut.mutate()}
          >
            {addTextMut.isPending ? '写入中…' : '写入并切片'}
          </Button>
        </div>
      </div>

      {/* 文档列表 */}
      <div className="space-y-1">
        <div className="text-meta font-medium text-muted-foreground">已入库文档</div>
        {docsQuery.isPending && <p className="text-meta text-muted-foreground">读取文档列表…</p>}
        {docsQuery.data?.length === 0 && (
          <p className="text-meta text-muted-foreground">暂无文档，请上传 PDF/DOCX/TXT 或在上方粘贴文本。</p>
        )}
        <div className="max-h-36 space-y-1 overflow-y-auto">
          {docsQuery.data?.map((doc) => (
            <div
              key={doc.doc_id}
              className="flex items-center justify-between gap-2 rounded-ctl border border-border bg-background px-2 py-1"
            >
              <div className="min-w-0">
                <div className="truncate text-small text-foreground">{doc.title}</div>
                <div className="text-meta text-muted-foreground">
                  {doc.char_count} 字 · {doc.chunk_count} 切片
                </div>
              </div>
              <button
                type="button"
                className="p-1 text-muted-foreground hover:text-destructive"
                title="删除文档"
                onClick={() => deleteDocMut.mutate(doc.doc_id)}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* 检索效果试跑 */}
      <div className="space-y-1.5 border-t border-border pt-2">
        <div className="flex gap-1.5">
          <Input
            placeholder="输入关键词测试该知识库召回…"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void runSearch()
            }}
          />
          <Button type="button" size="sm" variant="outline" disabled={searching} onClick={() => void runSearch()}>
            <Search className="mr-1 h-3.5 w-3.5" />
            测试召回
          </Button>
        </div>
        {hits !== null && (
          <div className="max-h-32 space-y-1 overflow-y-auto">
            {hits.length === 0 ? (
              <p className="text-meta text-muted-foreground">未命中相关切片</p>
            ) : (
              hits.map((h) => (
                <div key={`${h.doc_id}-${h.chunk_index}`} className="rounded-ctl border border-border bg-secondary/30 p-1.5 text-meta">
                  <div className="font-medium text-foreground">
                    [{h.doc_title} #片段{h.chunk_index}] · 相关度 {h.score}
                  </div>
                  <p className="line-clamp-2 text-muted-foreground">{h.content}</p>
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </div>
  )
}
