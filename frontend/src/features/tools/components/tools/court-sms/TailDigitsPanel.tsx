import { ShieldCheck } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { CourtSmsCollectCapability } from '../../../api'
import { FIELD } from '../../../ui'
import { capabilityHint, normalizeTailDigits } from './collect-messages'

/**
 * 「手机号后四位」录入区：一张网送达页在给文书之前要做一次身份核验，
 * 律师手上只有短信，后四位是他唯一需要补的信息。
 *
 * 为什么单独一个框而不是让律师连网址一起贴：核验要的是**这四位**，
 * 贴全文进来还得靠人找，找错一位就白跑一趟法院接口。
 */
export function TailDigitsPanel({
  digits,
  onDigitsChange,
  capability,
  disabled,
  required,
  progressText,
}: {
  digits: string
  onDigitsChange: (value: string) => void
  capability: CourtSmsCollectCapability | null
  disabled?: boolean
  /** 无插件的机型只能靠浏览器过核验：不填这四位整条链路都走不通，所以标成必填 */
  required?: boolean
  progressText?: string
}) {
  return (
    <div className="flex flex-col gap-[7px]">
      <div className="relative">
        <ShieldCheck className="pointer-events-none absolute left-[9px] top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          aria-label="手机号后四位"
          aria-required={required}
          required={required}
          className={cn(FIELD, 'pl-[28px] tracking-[0.35em] @max-[280px]:pl-6 @max-[280px]:py-1 @max-[280px]:tracking-[0.2em]')}
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={4}
          placeholder="手机号后四位"
          value={digits}
          disabled={disabled}
          onChange={(e) => onDigitsChange(normalizeTailDigits(e.target.value))}
        />
      </div>
      <p className="line-clamp-2 text-micro leading-[1.4] text-muted-foreground @max-[280px]:leading-[1.3]">
        {required && <span className="mr-1 text-destructive">必填</span>}
        {progressText || capabilityHint(capability)}
      </p>
    </div>
  )
}
