"""财产线索附件 file_path 相对路径收敛（b-0081-f7）。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.client.models import PropertyClue, PropertyClueAttachment
from apps.client.services.property_clue_service import PropertyClueService
from apps.core.exceptions import ValidationException
from apps.testing.factories import ClientFactory


def _clue() -> PropertyClue:
    return PropertyClue.objects.create(client=ClientFactory(client_type="natural"), clue_type="bank", content="")


@pytest.mark.django_db
class TestAttachmentFilePathNormalizedToMediaRelative:
    def test_upload_persists_media_relative_path(self, tmp_path: Path) -> None:
        clue = _clue()
        rel_path = f"property_clue_attachments/{clue.pk}/evidence.jpg"
        port = MagicMock()
        port.save_file.return_value = tmp_path / rel_path
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            attachment = PropertyClueService(file_upload_port=port).add_attachment_from_upload(
                clue_id=clue.pk, uploaded_file=SimpleUploadedFile("evidence.jpg", b"data")
            )
        attachment.refresh_from_db()
        assert attachment.file_path == rel_path
        assert PropertyClueAttachment.objects.get(pk=attachment.pk).file_path == rel_path

    def test_dotdot_path_rejected(self) -> None:
        clue = _clue()
        with pytest.raises(ValidationException) as exc_info:
            PropertyClueService().add_attachment(clue_id=clue.pk, file_path="../escape.jpg", file_name="escape.jpg")
        assert exc_info.value.code == "INVALID_FILE_PATH"
