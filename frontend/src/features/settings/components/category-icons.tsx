/**
 * 配置分类图标映射组件（固定表渲染，不在 render 期间动态构造组件引用）。
 */
import {
  Bot,
  Building2,
  Cloud,
  Cpu,
  FileCode2,
  FileText,
  Globe,
  Mail,
  MessageCircle,
  MessageSquare,
  Scale,
  ScanText,
  Send,
  Settings2,
  SlidersHorizontal,
} from 'lucide-react'

export function CategoryIcon({ category, className = 'size-3.5' }: { category: string; className?: string }) {
  switch (category) {
    case 'feishu':
      return <Send className={className} aria-hidden />
    case 'dingtalk':
      return <MessageSquare className={className} aria-hidden />
    case 'wechat_work':
      return <Building2 className={className} aria-hidden />
    case 'wechat_local':
      return <MessageCircle className={className} aria-hidden />
    case 'telegram':
      return <Send className={className} aria-hidden />
    case 'court_sms':
      return <Scale className={className} aria-hidden />
    case 'email':
      return <Mail className={className} aria-hidden />
    case 'ocr':
      return <ScanText className={className} aria-hidden />
    case 'onlyoffice':
      return <FileText className={className} aria-hidden />
    case 'document_parsing':
      return <FileCode2 className={className} aria-hidden />
    case 'ai':
      return <Bot className={className} aria-hidden />
    case 'llm':
      return <Cpu className={className} aria-hidden />
    case 'enterprise_data':
      return <Building2 className={className} aria-hidden />
    case 'scraper':
      return <Globe className={className} aria-hidden />
    case 'cloud_storage':
      return <Cloud className={className} aria-hidden />
    case 'general':
      return <SlidersHorizontal className={className} aria-hidden />
    default:
      return <Settings2 className={className} aria-hidden />
  }
}
