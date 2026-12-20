import { SquirrelPet } from '@/components/shared/SquirrelPet'

/** 会话恢复和登录页共用同一块左上角铭牌。 */
export function LoginMark() {
  return (
    <header className="fc-mark">
      <SquirrelPet size={32} />
      <strong>法穿</strong>
      <span className="fc-mark__meta">SI Copilot</span>
    </header>
  )
}
