"""
Documents Admin 模块

包含所有文书生成相关的 Django Admin 配置.
"""

from .audit_log_admin import TemplateAuditLogAdmin
from .document_spec_admin import DocumentSpecAdmin
from .document_template_admin import DocumentTemplateAdmin
from .external_template_admin import ExternalTemplateAdmin
from .folder_binding_admin import DocumentTemplateFolderBindingAdmin
from .folder_slot_admin import FolderSlotAdmin
from .folder_template_admin import FolderTemplateAdmin
from .placeholder_overview_admin import PlaceholderOverviewAdmin
from .preservation_renewal_admin import PreservationRenewalRecordAdmin
from .proxy_matter_rule_admin import ProxyMatterRuleAdmin

__all__ = [
    "FolderTemplateAdmin",
    "DocumentTemplateAdmin",
    "DocumentSpecAdmin",
    "DocumentTemplateFolderBindingAdmin",
    "FolderSlotAdmin",
    "ProxyMatterRuleAdmin",
    "ExternalTemplateAdmin",
    "PlaceholderOverviewAdmin",
    "TemplateAuditLogAdmin",
    "PreservationRenewalRecordAdmin",
]
