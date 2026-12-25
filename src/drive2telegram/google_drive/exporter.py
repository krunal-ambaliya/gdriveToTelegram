"""Google Workspace file export mapping and format resolution."""

from __future__ import annotations

from dataclasses import dataclass

from drive2telegram.core.constants import (
    GDRIVE_EXPORT_ALTERNATIVES,
    GDRIVE_EXPORT_MAX_BYTES,
    GDRIVE_WORKSPACE_EXPORTS,
)


@dataclass(frozen=True)
class ExportTarget:
    export_mime_type: str
    extension: str
    suggested_filename: str
    max_export_bytes: int = GDRIVE_EXPORT_MAX_BYTES


def is_workspace_file(mime_type: str) -> bool:
    return mime_type in GDRIVE_WORKSPACE_EXPORTS


def resolve_export_target(
    original_name: str,
    source_mime_type: str,
    preferred_format: str | None = None,
) -> ExportTarget | None:
    """Resolve the export MIME type and output filename for a Google Workspace file."""
    if source_mime_type not in GDRIVE_WORKSPACE_EXPORTS:
        return None
    if preferred_format:
        alts = GDRIVE_EXPORT_ALTERNATIVES.get(source_mime_type, {})
        key = preferred_format.lower().lstrip(".")
        if key in alts:
            export_mime, ext = alts[key]
        else:
            export_mime, ext = GDRIVE_WORKSPACE_EXPORTS[source_mime_type]
    else:
        export_mime, ext = GDRIVE_WORKSPACE_EXPORTS[source_mime_type]

    suggested = original_name if original_name.lower().endswith(ext) else f"{original_name}{ext}"
    return ExportTarget(
        export_mime_type=export_mime,
        extension=ext,
        suggested_filename=suggested,
    )


WORKSPACE_EXPORT_WARNING = (
    "Exporting Google Workspace files (Docs, Sheets, Slides, Drawings) may not preserve "
    "version history, comments, sharing permissions, or Google-specific features. "
    "Originals are never automatically deleted by default."
)
