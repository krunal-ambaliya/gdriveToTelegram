"""System diagnostics, environment detection, and profile recommendations."""

from __future__ import annotations

import asyncio
import importlib.metadata
import platform
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from drive2telegram.core.config import AppConfig
from drive2telegram.core.constants import TransferProfileName
from drive2telegram.storage.database import Database
from drive2telegram.utils.filesystem import get_disk_usage
from drive2telegram.utils.formatting import format_bytes
from drive2telegram.utils.network import check_dns, check_tls


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    status: str = "PASS"


@dataclass
class SystemInfo:
    os_name: str
    python_version: str
    cpu_cores: int
    ram_total_bytes: int
    ram_available_bytes: int
    disk_total_bytes: int
    disk_free_bytes: int


@dataclass
class DiagnosticReport:
    checks: list[CheckResult] = field(default_factory=list)
    system: SystemInfo | None = None
    recommended_profile: TransferProfileName = TransferProfileName.BALANCED
    measured_download_bps: float | None = None
    measured_upload_bps: float | None = None

    @property
    def all_passed(self) -> bool:
        return all(c.passed for c in self.checks)


def detect_system_info(target_dir: Path | None = None) -> SystemInfo:
    vm = psutil.virtual_memory()
    disk_total, _disk_used, disk_free = get_disk_usage(target_dir or Path.cwd())
    return SystemInfo(
        os_name=f"{platform.system()} {platform.release()}",
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        cpu_cores=psutil.cpu_count(logical=True) or 1,
        ram_total_bytes=int(vm.total),
        ram_available_bytes=int(vm.available),
        disk_total_bytes=int(disk_total),
        disk_free_bytes=int(disk_free),
    )


def recommend_profile(
    system: SystemInfo,
    download_bps: float | None = None,
    upload_bps: float | None = None,
) -> TransferProfileName:
    if system.ram_total_bytes < 2 * 1024**3 or system.cpu_cores <= 1:
        return TransferProfileName.ECO
    if download_bps is not None and upload_bps is not None:
        if download_bps >= 30 * 1024**2 and upload_bps >= 15 * 1024**2 and system.ram_total_bytes >= 4 * 1024**3:
            return TransferProfileName.TURBO
        if download_bps < 5 * 1024**2 or upload_bps < 2 * 1024**2:
            return TransferProfileName.ECO
    if system.cpu_cores >= 4 and system.ram_total_bytes >= 6 * 1024**3:
        return TransferProfileName.BALANCED
    return TransferProfileName.BALANCED


def benchmark_disk_io(temp_dir: Path, size_bytes: int = 8 * 1024 * 1024) -> tuple[float, float]:
    """Measure sequential write and read speeds (bytes/sec) and clean up."""
    temp_dir.mkdir(parents=True, exist_ok=True)
    block = b"\x5a" * (1024 * 1024)
    fd, raw_path = tempfile.mkstemp(prefix="d2t_bench_", dir=str(temp_dir))
    path = Path(raw_path)
    try:
        written = 0
        t0 = time.monotonic()
        with open(fd, "wb") as handle:
            while written < size_bytes:
                to_write = min(len(block), size_bytes - written)
                handle.write(block[:to_write])
                written += to_write
            handle.flush()
        write_elapsed = max(0.001, time.monotonic() - t0)

        t1 = time.monotonic()
        with open(path, "rb") as handle:
            while handle.read(len(block)):
                pass
        read_elapsed = max(0.001, time.monotonic() - t1)
        return written / write_elapsed, written / read_elapsed
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def check_dependencies() -> tuple[bool, str]:
    required = ("telethon", "google-auth", "aiohttp", "typer", "rich", "questionary", "aiosqlite", "pydantic", "psutil")
    missing: list[str] = []
    for pkg in required:
        try:
            importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            missing.append(pkg)
    if missing:
        return False, f"Missing: {', '.join(missing)}"
    return True, "All required packages installed"


async def run_diagnostics(
    config: AppConfig,
    database: Database | None = None,
    google_checker: Any = None,
    telegram_checker: Any = None,
) -> DiagnosticReport:
    """Run non-destructive environment, connectivity, DB, and disk diagnostics."""
    temp_dir = Path(config.storage.temp_directory)
    sys_info = detect_system_info(temp_dir)
    report = DiagnosticReport(system=sys_info)

    # Python version
    py_ok = sys.version_info >= (3, 12)
    report.checks.append(
        CheckResult(
            name="Python version",
            passed=py_ok,
            detail=sys_info.python_version,
            status="PASS" if py_ok else "FAIL",
        )
    )

    # Dependencies
    deps_ok, deps_detail = check_dependencies()
    report.checks.append(
        CheckResult(
            name="Dependencies",
            passed=deps_ok,
            detail=deps_detail,
            status="PASS" if deps_ok else "FAIL",
        )
    )

    # DNS & TLS
    dns_ok, dns_detail = await check_dns("www.googleapis.com")
    report.checks.append(
        CheckResult(
            name="DNS resolution",
            passed=dns_ok,
            detail=dns_detail,
            status="PASS" if dns_ok else "FAIL",
        )
    )
    tls_ok, tls_detail = await check_tls("www.googleapis.com")
    report.checks.append(
        CheckResult(
            name="TLS connectivity",
            passed=tls_ok,
            detail=tls_detail,
            status="PASS" if tls_ok else "FAIL",
        )
    )

    # Google Drive API & auth
    if google_checker is not None:
        g_ok, g_detail = await google_checker()
        report.checks.append(
            CheckResult(
                name="Google Drive API",
                passed=bool(g_ok),
                detail=str(g_detail),
                status="PASS" if g_ok else "FAIL",
            )
        )
    else:
        report.checks.append(
            CheckResult(
                name="Google Drive API",
                passed=False,
                detail="Not configured",
                status="WARN",
            )
        )

    # Telegram connection & upload permission
    if telegram_checker is not None:
        t_ok, t_detail = await telegram_checker()
        report.checks.append(
            CheckResult(
                name="Telegram connection",
                passed=bool(t_ok),
                detail=str(t_detail),
                status="PASS" if t_ok else "FAIL",
            )
        )
    else:
        report.checks.append(
            CheckResult(
                name="Telegram connection",
                passed=False,
                detail="Not configured",
                status="WARN",
            )
        )

    # SQLite database integrity
    if database is not None:
        try:
            ok = await database.integrity_check()
            report.checks.append(
                CheckResult(
                    name="SQLite database",
                    passed=ok,
                    detail="ok" if ok else "Integrity check failed",
                    status="PASS" if ok else "FAIL",
                )
            )
        except Exception as exc:
            report.checks.append(
                CheckResult(
                    name="SQLite database",
                    passed=False,
                    detail=str(exc),
                    status="FAIL",
                )
            )

    # Temporary storage & disk I/O
    min_free = 512 * 1024 * 1024
    disk_ok = sys_info.disk_free_bytes >= min_free
    try:
        w_bps, r_bps = await asyncio.to_thread(benchmark_disk_io, temp_dir, 4 * 1024 * 1024)
        disk_detail = (
            f"{format_bytes(sys_info.disk_free_bytes)} free "
            f"(write {format_bytes(w_bps)}/s, read {format_bytes(r_bps)}/s)"
        )
    except Exception as exc:
        disk_ok = False
        disk_detail = f"Write test failed: {exc}"
    report.checks.append(
        CheckResult(
            name="Temporary storage",
            passed=disk_ok,
            detail=disk_detail,
            status="PASS" if disk_ok else "FAIL",
        )
    )

    report.recommended_profile = recommend_profile(sys_info)
    return report
