import { clsx, type ClassValue } from "clsx"
import { extendTailwindMerge } from "tailwind-merge"

/**
 * `twMerge` 必须显式认识我们的字号令牌，否则它会**把字号删掉**。
 *
 * ## 踩过的坑（2026-12-06，真机复现）
 *
 * `tailwind-merge` 判断 `text-*` 是「字号」还是「文字颜色」，靠的是内置的类名表 +
 * 任意值类型推断：`text-[10px]` 带长度单位 → 认作字号；`text-red-500` → 认作颜色。
 * 我们把这套任意值换成了语义名 `text-micro / text-meta / …`，它们**不在它的表里**，
 * 于是被归进「颜色」组。后果是同一元素只要还有一个真颜色类（`text-secondary-foreground`），
 * 两者就判定为冲突，后出现的那个赢 —— 颜色留下，**字号整条被丢弃**。
 *
 * 现象：卡片标题、徽标、计数全部回退成继承的 16px，整页"字号集体偏大"，
 * 而且没有任何报错；只有不经过 `cn()` 的元素（部分导航项）看起来是正常的。
 *
 * 修复：把 8 档字号注册进 `font-size` 组（值与 `DESIGN.md` §1、`index.css` 的
 * `--text-*` 一一对应，改标尺时三处一起改）。
 */
export const TEXT_SIZE_TOKENS = ["micro", "meta", "small", "body", "lead", "title", "display", "hero"] as const

const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [{ text: [...TEXT_SIZE_TOKENS] }],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
