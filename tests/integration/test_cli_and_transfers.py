"""End-to-end mocked pipeline and CLI smoke tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from typer.testing import CliRunner

from drive2telegram.backup.manifest import ManifestManager
from drive2telegram.cli import app
from drive2telegram.core.config import AppConfig
from drive2telegram.engine.scheduler import TransferScheduler
from drive2telegram.google_drive.downloader import DownloadResult
from drive2telegram.storage.database import Database
from drive2telegram.storage.repositories import SettingsRepository, TransferRepository
from drive2telegram.storage.temp_manager import TempStorageManager
from drive2telegram.telegram.uploader import UploadResult
from drive2telegram.utils.checksum import compute_hashes_sync


def test_cli_help_and_version() -> None:
    runner = CliRunner()
    res_ver = runner.invoke(app, ["--version"])
    assert res_ver.exit_code == 0
    assert "Drive2Telegram v" in res_ver.stdout

    res_help = runner.invoke(app, ["--help"])
    assert res_help.exit_code == 0
    for cmd in ("setup", "doctor", "transfer", "queue", "history", "verify", "restore", "cleanup", "worker"):
        assert cmd in res_help.stdout


async def test_scheduler_end_to_end_mocked_pipeline(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.transfer.download_workers = 2
    cfg.transfer.upload_workers = 2
    cfg.storage.temp_directory = str(tmp_path / "temp")
    cfg.storage.manifests_directory = str(tmp_path / "manifests")

    db = Database(tmp_path / "pipe.db")
    await db.connect()
    try:
        trepo = TransferRepository(db)
        srepo = SettingsRepository(db)
        temp_mgr = TempStorageManager(tmp_path / "temp", max_storage_gb=1.0, safety_reserve_bytes=0)
        manifest_mgr = ManifestManager(trepo, tmp_path / "manifests")

        await trepo.create_job(
            job_id="job_p1",
            job_name="MockJob",
            source_account_id="g1",
            destination_account_id="t1",
            destination_id="d1",
            transfer_mode="multi_file",
        )
        # Include an empty file and a unicode-named file
        file_payloads = {
            "f_empty": b"",
            "f_uni": b"hello telegram backup \xf0\x9f\x9a\x80" * 50,
        }
        names = {"f_empty": "empty.txt", "f_uni": "résumé_バックアップ.txt"}
        for fid, data in file_payloads.items():
            await trepo.add_file(
                file_id=fid,
                job_id="job_p1",
                gdrive_file_id=f"gd_{fid}",
                original_filename=names[fid],
                original_path=f"My Drive/{names[fid]}",
                file_size=len(data),
            )

        fake_downloader = MagicMock()

        async def _dl(*, file_id: str, dest_path: Path, **kwargs) -> DownloadResult:
            key = file_id.removeprefix("gd_")
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(file_payloads[key])
            sha, md5 = compute_hashes_sync(dest_path)
            return DownloadResult(path=dest_path, size_bytes=len(file_payloads[key]), sha256=sha, md5=md5)

        fake_downloader.download_file = AsyncMock(side_effect=_dl)

        fake_tg = MagicMock()
        fake_tg.max_file_bytes.return_value = 2 * 1024**3
        fake_tg.recommended_split_bytes.return_value = 1024**3
        fake_tg.is_premium = False
        msg_counter = 100

        async def _upload_file(**kwargs) -> UploadResult:
            nonlocal msg_counter
            msg_counter += 1
            fp: Path = kwargs["file_path"]
            return UploadResult(message_id=msg_counter, peer_id=-1001, document_size=fp.stat().st_size)

        scheduler = TransferScheduler(
            config=cfg,
            transfer_repo=trepo,
            settings_repo=srepo,
            temp_manager=temp_mgr,
            manifest_manager=manifest_mgr,
            drive_downloader=fake_downloader,
            tg_client=fake_tg,
            destination={"id": "d1", "peer_id": -1001, "topic_id": None},
        )

        # Patch FastTelegramUploader used inside scheduler run
        from unittest.mock import patch

        with patch("drive2telegram.engine.scheduler.FastTelegramUploader") as mock_ul_cls:
            inst = MagicMock()
            inst.upload_file = AsyncMock(side_effect=_upload_file)
            mock_ul_cls.return_value = inst

            metrics = await scheduler.run_job("job_p1")

        assert metrics.completed_files == 2
        assert metrics.failed_files == 0
        manifest_file = tmp_path / "manifests" / "job_p1.manifest.json"
        assert manifest_file.exists()
        assert len(await trepo.list_history()) == 2
    finally:
        await db.close()
