"""Reads the text in pictures and in pages that are only a picture, on this computer and without a network.

Windows can draw a page and read it by itself. On Linux `pdftoppm` and `tesseract` do that, where somebody installed them.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_LONGEST_SIDE = 3072
_MOST_LETTERS = 32_768

# The parts of Windows answer later, and PowerShell cannot wait for them by itself. The path and the page come from the
# environment, so that no name can be read as a command.
_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$waits = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$gives = $waits | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$ends = $waits | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Get-Later($what, $type) { $task = $gives.MakeGenericMethod($type).Invoke($null, @($what)); $task.Wait(); $task.Result }
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
[void][Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
[void][Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$file = Get-Later ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:HG_SEE_PATH)) ([Windows.Storage.StorageFile])
if ($env:HG_SEE_PAGE) {
    $whole = Get-Later ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
    $page = $whole.GetPage([uint32]$env:HG_SEE_PAGE - 1)
    $scale = [Math]::Min(3, SIDE / [Math]::Max($page.Size.Width, $page.Size.Height))
    $how = New-Object Windows.Data.Pdf.PdfPageRenderOptions
    $how.DestinationWidth = [uint32][Math]::Max(1, $page.Size.Width * $scale)
    $how.DestinationHeight = [uint32][Math]::Max(1, $page.Size.Height * $scale)
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $ends.Invoke($null, @($page.RenderToStreamAsync($stream, $how))).Wait()
} else {
    $stream = Get-Later ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
}
$decoder = Get-Later ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
if ($decoder.PixelWidth -gt 16384 -or $decoder.PixelHeight -gt 16384) { exit 3 }
$scale = [Math]::Min(1, SIDE / [Math]::Max($decoder.PixelWidth, $decoder.PixelHeight))
$smaller = New-Object Windows.Graphics.Imaging.BitmapTransform
$smaller.ScaledWidth = [uint32][Math]::Max(1, $decoder.PixelWidth * $scale)
$smaller.ScaledHeight = [uint32][Math]::Max(1, $decoder.PixelHeight * $scale)
$picture = Get-Later ($decoder.GetSoftwareBitmapAsync('Bgra8', 'Premultiplied', $smaller, 'RespectExifOrientation', 'DoNotColorManage')) ([Windows.Graphics.Imaging.SoftwareBitmap])
$reader = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $reader) { exit 4 }
(Get-Later ($reader.RecognizeAsync($picture)) ([Windows.Media.Ocr.OcrResult])).Lines | ForEach-Object { $_.Text }
"""


class CannotSee(Exception):
    """Nothing here can read pictures, or this one could not be read."""


def read_picture(path: str, page: int | None = None, *, patience: float) -> str:
    """The lines in a picture, or on one page of a PDF. Raises `TimeoutError` after `patience` seconds."""
    until = _run_windows if sys.platform == "win32" else _run_linux
    try:
        return until(path, page, patience)[:_MOST_LETTERS]
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise CannotSee from exc


def _lines(out: bytes) -> str:
    return "\n".join(line.rstrip() for line in out.decode("utf-8", "replace").splitlines() if line.strip())


def _run_windows(path: str, page: int | None, patience: float) -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    done = subprocess.run(
        [rf"{root}\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
         _WINDOWS.replace("SIDE", str(_LONGEST_SIDE))],
        env={**os.environ, "HG_SEE_PATH": os.path.abspath(path), "HG_SEE_PAGE": str(page or "")},
        stdin=subprocess.DEVNULL, capture_output=True, timeout=patience, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )  # fmt: skip
    if done.returncode:
        raise CannotSee
    return _lines(done.stdout)


def _run_linux(path: str, page: int | None, patience: float) -> str:
    draws, reads = shutil.which("pdftoppm"), shutil.which("tesseract")
    if not reads or (page and not draws):
        raise CannotSee
    with tempfile.TemporaryDirectory(prefix="hg-see-") as folder:
        if page:
            picture = Path(folder) / "page"
            subprocess.run(
                [str(draws), "-png", "-singlefile", "-scale-to", str(_LONGEST_SIDE), "-f", str(page), "-l", str(page), path, str(picture)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=patience, check=True,
            )  # fmt: skip
            path = f"{picture}.png"
        done = subprocess.run(
            [reads, path, "stdout"], stdin=subprocess.DEVNULL, capture_output=True, timeout=patience, check=True,
        )  # fmt: skip
    return _lines(done.stdout)
