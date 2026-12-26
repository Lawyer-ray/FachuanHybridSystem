/**
 * OnlyOffice 不可用时的离线纸面：只读、不参与保存。
 *
 * 文案必须与 demo docx 的关键条款逐字一致（第 4 条是泰方要改的那句），
 * 否则断网演示时观众会看到两份不同合同的截图。
 */
export function ContractPreview() {
  const clauses = [
    '第 1 条 / Clause 1  服务范围 / Scope of Services：为甲方泰国工厂提供 24 小时门卫、访客登记与厂区巡逻。',
    '第 4 条 / Clause 4  保安人员资质与许可 / Personnel：乙方应保证其保安人员具备相应资质。',
    '第 7 条 / Clause 7  争议解决 / Dispute Resolution：提交泰国仲裁院仲裁。',
  ]
  return (
    <div className="h-[calc(var(--app-vh)*62)] min-h-[420px] overflow-auto bg-muted p-6">
      <div className="mx-auto min-h-full w-[min(720px,100%)] bg-white px-10 py-8 shadow-sm">
        <h3 className="text-center text-lead font-semibold">保安服务合同 / SECURITY SERVICES AGREEMENT</h3>
        <p className="mt-1 text-center text-micro text-muted-foreground">演示合同 · 样例 · 中英双语</p>
        <div className="mt-6 space-y-3 text-body leading-[1.9]">
          {clauses.map((c) => (
            <p key={c}>{c}</p>
          ))}
          <p className="text-meta text-muted-foreground">（OnlyOffice 不可用时的离线纸面，不参与保存）</p>
        </div>
      </div>
    </div>
  )
}
