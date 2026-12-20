import { useEffect, useState } from 'react'

import { readStoredRailOpen, storeRailOpen } from '../persistence'

/** 独立页和抽屉共享常驻偏好。窄屏列表只在本次窄屏期间有效，不能盖住恢复后的两栏。 */
export function useSessionRail(railCapable: boolean) {
  const [railOpen, setRailOpen] = useState(readStoredRailOpen)
  const [overlayOpen, setOverlayOpen] = useState(false)
  useEffect(() => {
    if (railCapable) setOverlayOpen(false)
  }, [railCapable])

  function toggleList() {
    if (!railCapable) {
      setOverlayOpen((open) => !open)
      return
    }
    setRailOpen(!railOpen)
    storeRailOpen(!railOpen)
  }

  return {
    railVisible: railCapable && railOpen,
    listOverlayOpen: !railCapable && overlayOpen,
    toggleList,
    closeOverlay: () => setOverlayOpen(false),
  }
}
