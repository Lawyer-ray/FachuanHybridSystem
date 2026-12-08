import type { CaseType } from './TypePicker'

/**
 * 从项目名里认**明确的**案型线索——认不出就返回 null，不猜。
 *
 * 只在律师没自己点过类型 chip 时生效：点过之后 `caseTypePicked` 为真，再改项目名也不会
 * 把手选的类型冲掉（改一个字就换掉人选的类型，比不推断更烦）。
 *
 * 顺序有意义：「劳动」必须排在「商事仲裁」之前，否则「劳动仲裁」会被 仲裁 抢走；
 * 这里刻意不认光秃秃的「仲裁」二字（劳动仲裁 ≠ 商事仲裁）。
 *
 * 单独一个文件是为了让对话框本体守住 450 行硬红线，同时这份规则能被单测直接命中。
 */
const CASE_TYPE_HINTS: ReadonlyArray<{ type: CaseType; words: readonly string[] }> = [
  { type: 'criminal', words: ['刑事'] },
  { type: 'labor', words: ['劳动', '工伤'] },
  { type: 'administrative', words: ['行政'] },
  { type: 'intl', words: ['商事仲裁', '涉外', '国际贸易'] },
  { type: 'advisor', words: ['常法', '顾问'] },
  { type: 'special', words: ['专项'] },
]

export function inferCaseType(text: string): CaseType | null {
  for (const rule of CASE_TYPE_HINTS) {
    if (rule.words.some((word) => text.includes(word))) return rule.type
  }
  return null
}
