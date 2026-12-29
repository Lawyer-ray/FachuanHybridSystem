"""文件响应策略不改变下载内容、范围或网关转发。"""

from io import BytesIO

import pytest
from django.http import FileResponse, HttpResponse, StreamingHttpResponse

from apps.core.http.download import apply_private_file_headers


@pytest.mark.parametrize("mode", ["attachment", "range", "accel"])
def test_private_file_headers(mode):
    if mode == "attachment":
        response = FileResponse(BytesIO(b"sample"), as_attachment=True, filename="test.pdf")
    elif mode == "range":
        response = StreamingHttpResponse([b"sam"], status=206, headers={"Content-Range": "bytes 0-2/6"})
    else:
        response = HttpResponse(headers={"X-Accel-Redirect": "/protected_media/test.pdf"})

    original = dict(response.items())
    response["Cache-Control"] = "public"
    apply_private_file_headers(response)
    assert response["Cache-Control"] == "private, no-store"
    assert response["Referrer-Policy"] == "no-referrer"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert original.items() <= dict(response.items()).items()
    if mode == "range":
        assert response.status_code == 206
        assert b"".join(response.streaming_content) == b"sam"
    elif mode == "attachment":
        assert b"".join(response.streaming_content) == b"sample"
