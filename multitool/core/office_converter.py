"""Office documents (Word, PowerPoint, Excel) to PDF converter.

On Windows, uses Microsoft Office COM automation first (preserving exact layout),
with automatic fallback to LibreOffice (`soffice --headless --convert-to pdf`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from multitool.utils.ffmpeg_helper import CancelledError, ProgressCallback, get_subprocess_flags
from multitool.utils.file_utils import unique_output_path

WORD_EXTENSIONS = {".docx", ".doc"}
POWERPOINT_EXTENSIONS = {".pptx", ".ppt"}
EXCEL_EXTENSIONS = {".xlsx", ".xls"}
OFFICE_EXTENSIONS = WORD_EXTENSIONS | POWERPOINT_EXTENSIONS | EXCEL_EXTENSIONS


def find_libreoffice() -> str | None:
    """Locate LibreOffice `soffice` executable across Windows, Linux, and macOS."""
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found

    candidates: list[Path] = []
    if sys.platform == "win32":
        for env_var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_var)
            if base:
                candidates.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
                candidates.append(Path(base) / "Programs" / "LibreOffice" / "program" / "soffice.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"))

    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def _convert_via_windows_com(src: Path, out_pdf: Path, progress_cb: ProgressCallback | None) -> bool:
    """Attempt conversion via installed Microsoft Office COM automation (Windows only).

    Returns True on success, False if MS Office / pywin32 is unavailable.
    Raises RuntimeError if Office started but failed to export the specific file.
    """
    if sys.platform != "win32":
        return False

    try:
        import pythoncom  # type: ignore[import-untyped]
        import win32com.client  # type: ignore[import-untyped]
    except ImportError:
        return False

    ext = src.suffix.lower()
    abs_src = os.path.abspath(str(src))
    abs_out = os.path.abspath(str(out_pdf))

    pythoncom.CoInitialize()
    app = None
    doc = None
    try:
        if ext in WORD_EXTENSIONS:
            if progress_cb:
                progress_cb(25.0, "Otevírám dokument v Microsoft Word…")
            try:
                app = win32com.client.DispatchEx("Word.Application")
            except Exception:
                return False
            app.Visible = False
            app.DisplayAlerts = 0
            doc = app.Documents.Open(abs_src, ReadOnly=True, ConfirmConversions=False)
            if progress_cb:
                progress_cb(65.0, "Exportuji Word dokument do PDF…")
            # wdFormatPDF = 17
            doc.SaveAs(abs_out, FileFormat=17)
            return out_pdf.is_file() and out_pdf.stat().st_size > 0

        if ext in POWERPOINT_EXTENSIONS:
            if progress_cb:
                progress_cb(25.0, "Otevírám prezentaci v Microsoft PowerPoint…")
            try:
                app = win32com.client.DispatchEx("PowerPoint.Application")
            except Exception:
                return False
            # WithWindow=False avoids flashing PowerPoint window
            doc = app.Presentations.Open(abs_src, ReadOnly=True, Untitled=False, WithWindow=False)
            if progress_cb:
                progress_cb(65.0, "Exportuji prezentaci do PDF…")
            # ppSaveAsPDF = 32
            doc.SaveAs(abs_out, 32)
            return out_pdf.is_file() and out_pdf.stat().st_size > 0

        if ext in EXCEL_EXTENSIONS:
            if progress_cb:
                progress_cb(25.0, "Otevírám sešit v Microsoft Excel…")
            try:
                app = win32com.client.DispatchEx("Excel.Application")
            except Exception:
                return False
            app.Visible = False
            app.DisplayAlerts = False
            doc = app.Workbooks.Open(abs_src, ReadOnly=True, UpdateLinks=0)
            if progress_cb:
                progress_cb(65.0, "Exportuji Excel sešit do PDF…")
            # xlTypePDF = 0
            doc.ExportAsFixedFormat(0, abs_out)
            return out_pdf.is_file() and out_pdf.stat().st_size > 0

        return False
    except Exception:
        # Let caller fall back to LibreOffice if COM failed (e.g. unlicensed/corrupt Office)
        return False
    finally:
        if doc is not None:
            try:
                if ext in POWERPOINT_EXTENSIONS:
                    doc.Close()
                else:
                    doc.Close(False)
            except Exception:
                pass
        if app is not None:
            try:
                app.Quit()
            except Exception:
                pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _convert_via_libreoffice(
    src: Path,
    out_pdf: Path,
    soffice: str,
    progress_cb: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> Path:
    """Convert an Office document to PDF using LibreOffice headless mode."""
    if cancel_event and cancel_event.is_set():
        raise CancelledError("Operace byla zrušena uživatelem.")

    if progress_cb:
        progress_cb(30.0, "Převádím dokument přes LibreOffice…")

    with tempfile.TemporaryDirectory(prefix="multitool_lo_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        # Use an isolated user profile so LibreOffice works even if another LibreOffice window is open
        profile_uri = (tmp_path / "profile").as_uri()
        cmd = [
            soffice,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            "--convert-to", "pdf",
            "--outdir", str(tmp_path),
            str(src),
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            creationflags=get_subprocess_flags(),
        )
        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")

        produced = tmp_path / f"{src.stem}.pdf"
        if not produced.is_file():
            pdfs = list(tmp_path.glob("*.pdf"))
            if pdfs:
                produced = pdfs[0]

        if res.returncode != 0 or not produced.is_file():
            err = (res.stderr or res.stdout).strip()
            raise RuntimeError(f"LibreOffice převod do PDF selhal:\n{err}")

        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), str(out_pdf))

    if progress_cb:
        progress_cb(100.0, "Hotovo")
    return out_pdf


def convert_office_to_pdf(
    src: Path,
    output_dir: Path,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Convert Word (.docx/.doc), PowerPoint (.pptx/.ppt), or Excel (.xlsx/.xls) to PDF."""
    if cancel_event and cancel_event.is_set():
        raise CancelledError("Operace byla zrušena uživatelem.")

    out_pdf = unique_output_path(output_dir, src.stem, "pdf")
    if progress_cb:
        progress_cb(10.0, f"Připravuji převod {src.name} do PDF…")

    # 1. Primary on Windows: Microsoft Office COM automation
    if _convert_via_windows_com(src, out_pdf, progress_cb):
        if progress_cb:
            progress_cb(100.0, "Hotovo")
        return out_pdf

    # 2. Fallback: LibreOffice headless
    soffice = find_libreoffice()
    if soffice:
        return _convert_via_libreoffice(src, out_pdf, soffice, progress_cb, cancel_event)

    # 3. Clear Czech message if neither is installed
    raise RuntimeError(
        "Pro převod Office dokumentů (PowerPoint, Word, Excel) do PDF je potřeba mít v počítači "
        "nainstalovaný Microsoft Office (Word / PowerPoint / Excel), nebo bezplatný LibreOffice "
        "(https://www.libreoffice.org/)."
    )
