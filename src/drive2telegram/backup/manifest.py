"""Backup manifest generation, persistence, import, and export."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from drive2telegram.storage.repositories import TransferRepository


@dataclass
class ManifestEntry:
    gdrive_file_id: str
    filename: str
    relative_path: str
    mime_type: str
    file_size: int
    source_modified_time: str
    sha256: str
    destination_id: str
    peer_id: int
    message_ids: list[int]
    uploaded_at: str
    is_split: bool = False
    verification_status: str = "NONE"
    part_checksums: list[str] = field(default_factory=list)
    part_sizes: list[int] = field(default_factory=list)
    backup_id: str = ""


@dataclass
class BackupManifest:
    version: int = 1
    job_id: str = ""
    job_name: str = ""
    generated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    entries: list[ManifestEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> BackupManifest:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = [ManifestEntry(**e) for e in raw.get("entries", [])]
        return cls(
            version=int(raw.get("version", 1)),
            job_id=str(raw.get("job_id", "")),
            job_name=str(raw.get("job_name", "")),
            generated_at=str(raw.get("generated_at", "")),
            entries=entries,
        )


class ManifestManager:
    """Builds and persists portable JSON backup manifests from SQLite state."""

    def __init__(self, repo: TransferRepository, manifests_dir: Path) -> None:
        self.repo = repo
        self.manifests_dir = Path(manifests_dir)
        self.manifests_dir.mkdir(parents=True, exist_ok=True)

    async def build_for_job(self, job_id: str) -> BackupManifest:
        job = await self.repo.get_job(job_id)
        files = await self.repo.list_files(job_id=job_id)
        entries: list[ManifestEntry] = []
        for f in files:
            msgs = await self.repo.get_messages_for_file(f["file_id"])
            if not msgs:
                continue
            parts = await self.repo.list_parts(f["file_id"], part_type="split_file")
            entries.append(
                ManifestEntry(
                    gdrive_file_id=str(f["gdrive_file_id"]),
                    filename=str(f["original_filename"]),
                    relative_path=str(f["original_path"]),
                    mime_type=str(f["mime_type"]),
                    file_size=int(f["file_size"]),
                    source_modified_time=str(f["source_modified_time"] or ""),
                    sha256=str(f["local_checksum"] or ""),
                    destination_id=str(msgs[0]["destination_id"]),
                    peer_id=int(msgs[0]["peer_id"]),
                    message_ids=[int(m["message_id"]) for m in msgs],
                    uploaded_at=str(msgs[0]["uploaded_at"]),
                    is_split=bool(f["is_split"]),
                    verification_status=str(f["verification_status"]),
                    part_checksums=[str(p["checksum"]) for p in parts],
                    part_sizes=[int(p["size_bytes"]) for p in parts],
                    backup_id=str(f["backup_id"] or ""),
                )
            )
        return BackupManifest(
            job_id=job_id,
            job_name=str(job["job_name"]) if job else job_id,
            entries=entries,
        )

    async def save_for_job(self, job_id: str, output_path: Path | None = None) -> Path:
        manifest = await self.build_for_job(job_id)
        target = output_path or (self.manifests_dir / f"{job_id}.manifest.json")
        return manifest.save(target)
