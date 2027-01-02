"""信息中转站 Admin 注册。"""

from apps.message_hub.admin.dispatch_job_admin import DispatchFollowUpAdmin, DispatchJobAdmin
from apps.message_hub.admin.inbox_archive_admin import InboxArchiveAdmin
from apps.message_hub.admin.inbox_message_admin import InboxMessageAdmin
from apps.message_hub.admin.message_source_admin import MessageSourceAdmin
from apps.message_hub.admin.returned_filing_admin import ReturnedFilingAdmin
from apps.message_hub.admin.upload_link_admin import ClientUploadLinkAdmin

__all__ = [
    "ClientUploadLinkAdmin",
    "DispatchFollowUpAdmin",
    "DispatchJobAdmin",
    "InboxArchiveAdmin",
    "InboxMessageAdmin",
    "MessageSourceAdmin",
    "ReturnedFilingAdmin",
]
