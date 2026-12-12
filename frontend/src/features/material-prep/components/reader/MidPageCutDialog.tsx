import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import type { MidPageCut } from '../../types'

/**
 * 页内切点的说明框：把机器的话原样说清，然后请律师自己去核。
 *
 * ## 为什么只有一个「知道了」
 *
 * 后端目前**不能按 y 真实切开**（`SegmentDraft.cut_candidates` 只透出候选、不动页码，
 * 见 `backend/apps/pdf_splitting/DISPATCH.md` 第八节「不在本批范围」）。这里若摆一个
 * 「在此切开」按钮，它要么什么也不做、要么只能按整页近似切——两种都是假功能。
 * 所以真正的动作是律师看过原页后自己在页缝处手点切开，本框只负责把「机器认为第几%处
 * 另起一份、依据是什么」讲清楚，不替他做决定。
 *
 * `y` 是千分比（1000 = 页底），说给律师听要换成百分比：千分比的「第 620 处」没人读得懂。
 */
export function MidPageCutDialog({ cut, onClose }: { cut: MidPageCut | null; onClose: () => void }) {
  if (!cut) return null
  const pct = Math.round(cut.y / 10)
  return (
    <AlertDialog open onOpenChange={(open) => !open && onClose()}>
      <AlertDialogContent size="sm">
        <AlertDialogHeader>
          <AlertDialogTitle>
            机器判断：本页第 {pct}% 处另起一份材料
            {cut.title ? `（标题：${cut.title}）` : ''}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {cut.reason ? `判断依据：${cut.reason}。` : ''}
            这只是版面特征（标题块位置）的推测，系统没有对原文做任何裁切。请人工确认后，
            需要分开的话在页缝处手动切开。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogAction onClick={onClose}>知道了</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
