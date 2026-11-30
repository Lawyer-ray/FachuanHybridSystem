import { Input } from '@/components/ui/input'
import type { Opinion, ThreeProperties } from '../../types'
import { selectCls } from '../field-styles'
import { OPINION_OPTIONS, THREE_KEYS, THREE_LABEL, type ThreeKey } from './item-form'

/**
 * 三性说明区：新建态（`enabled=false`）只给一句「保存后可填写」——三性要等明细存在
 * 后走补丁，先让人填了也会在保存时丢掉。
 */
export function ThreePropertiesFields({ enabled, value, onChange }: {
  enabled: boolean
  value: ThreeProperties
  onChange: (key: ThreeKey, patch: Partial<Opinion>) => void
}) {
  return (
    <section className="flex flex-col gap-2 border-t border-border-light pt-3">
      <span className="text-[12px] font-[600] text-secondary-foreground">三性说明</span>
      {enabled ? (
        THREE_KEYS.map((key) => (
          <div key={key} className="grid grid-cols-[56px_112px_1fr] items-center gap-2 max-[520px]:grid-cols-1">
            <span className="text-[12px] text-muted-foreground">{THREE_LABEL[key]}</span>
            <select
              aria-label={`${THREE_LABEL[key]}意见`}
              className={selectCls}
              value={value[key]?.opinion ?? ''}
              onChange={(e) => onChange(key, { opinion: e.target.value })}
            >
              <option value="">未填</option>
              {OPINION_OPTIONS.map((option) => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
            <Input
              aria-label={`${THREE_LABEL[key]}理由`}
              value={value[key]?.reason ?? ''}
              onChange={(e) => onChange(key, { reason: e.target.value })}
              placeholder="理由"
            />
          </div>
        ))
      ) : (
        <span className="text-[11px] text-muted-foreground">保存后可填写三性说明</span>
      )}
    </section>
  )
}
