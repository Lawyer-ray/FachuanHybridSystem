import { useRef, type ChangeEvent } from 'react'

import { Button } from '@/components/ui/button'
import type { EvidenceItem } from '../../types'
import { fileMetaText } from './item-form'

/**
 * 证据文件区：只负责「显示文件名/页数/大小 + 触发选择文件」，上传请求由抽屉发
 * （要按当前 item 的 id 发，且 toast 统一在抽屉里出）。
 */
export function EvidenceFileSection({ item, uploading, onPick }: {
  item: EvidenceItem | null
  uploading: boolean
  onPick: (e: ChangeEvent<HTMLInputElement>) => void
}) {
  const fileRef = useRef<HTMLInputElement>(null)
  return (
    <section className="border-t border-border-light pt-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[12px] font-[600] text-secondary-foreground">证据文件</div>
          <div className="mt-0.5 truncate text-[11.5px] text-muted-foreground">
            {item ? (item.has_file ? fileMetaText(item) : '未上传文件') : '保存后可上传文件'}
          </div>
        </div>
        {item ? (
          <>
            <Button size="sm" variant="outline" disabled={uploading} onClick={() => fileRef.current?.click()}>
              {item.has_file ? '替换' : '上传'}
            </Button>
            <input ref={fileRef} type="file" className="hidden" onChange={(e) => onPick(e)} />
          </>
        ) : null}
      </div>
    </section>
  )
}
