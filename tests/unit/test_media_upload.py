"""Tests for video/image media upload classification and video attributes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo

from drive2telegram.telegram.uploader import (
    StandardTelegramUploader,
    guess_mime_type,
    should_upload_as_document,
)


def test_should_upload_as_document_rules() -> None:
    # Videos default to inline media (full original quality in Telegram)
    assert should_upload_as_document("clip.mp4") is False
    assert should_upload_as_document("movie.MKV") is False
    assert should_upload_as_document("video.mov") is False
    # Split parts must ALWAYS stay documents
    assert should_upload_as_document("movie.mp4.part001", is_split=True) is True
    assert should_upload_as_document("movie.mp4", is_split=True) is True
    # Images stay documents by default to avoid Telegram photo recompression
    assert should_upload_as_document("photo.jpg") is True
    assert should_upload_as_document("photo.png") is True
    assert should_upload_as_document("photo.jpg", send_images_as_media=True) is False
    # Other files obey upload_as_document
    assert should_upload_as_document("backup.7z") is True
    assert should_upload_as_document("clip.mp4", send_videos_as_media=False) is True

    assert guess_mime_type("movie.mkv") == "video/x-matroska"
    assert guess_mime_type("clip.mp4") == "video/mp4"


async def test_standard_uploader_attaches_video_media_attributes(tmp_path: Path) -> None:
    vpath = tmp_path / "sample.mp4"
    vpath.write_bytes(b"0" * 1024)

    fake_msg = MagicMock()
    fake_msg.id = 77
    fake_msg.document.size = 1024

    fake_client = MagicMock()
    fake_client.send_file = AsyncMock(return_value=fake_msg)

    fake_tg = MagicMock()
    fake_tg.ensure_connected = AsyncMock(return_value=fake_client)

    uploader = StandardTelegramUploader(fake_tg)
    with (
        patch("drive2telegram.telegram.uploader._probe_video_metadata", new=AsyncMock(return_value=(120, 1920, 1080))),
        patch("drive2telegram.telegram.uploader._generate_video_thumbnail", new=AsyncMock(return_value=None)),
    ):
        res = await uploader.upload_file(
            peer_id=-100123,
            file_path=vpath,
            filename="sample.mp4",
            force_document=False,
        )

    assert res.message_id == 77
    kwargs = fake_client.send_file.await_args.kwargs
    assert kwargs["force_document"] is False
    assert kwargs["supports_streaming"] is True
    assert kwargs["mime_type"] == "video/mp4"
    attrs = kwargs["attributes"]
    assert any(isinstance(a, DocumentAttributeFilename) and a.file_name == "sample.mp4" for a in attrs)
    vid_attr = next(a for a in attrs if isinstance(a, DocumentAttributeVideo))
    assert (vid_attr.duration, vid_attr.w, vid_attr.h, vid_attr.supports_streaming) == (120, 1920, 1080, True)
