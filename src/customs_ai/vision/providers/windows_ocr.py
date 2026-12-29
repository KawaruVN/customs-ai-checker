"""Local Windows OCR with page-local text boxes for review."""

from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image

from customs_ai.vision.errors import OcrEngineUnavailableError, OcrFailedError
from customs_ai.vision.models import ProviderTextResult


# Send the PNG over stdin so no rendered customer page is written to disk.
_WINDOWS_OCR = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and
        $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' } |
    Select-Object -First 1
function Complete-Operation($Operation, [Type] $ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
if ($null -eq $engine) { exit 2 }
$bytes = [IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($bytes)
$stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
$writer = [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType=WindowsRuntime]::new($stream.GetOutputStreamAt(0))
$writer.WriteBytes($bytes.ToArray())
$null = Complete-Operation ($writer.StoreAsync()) ([uint32])
$null = $writer.DetachStream()
$stream.Seek(0)
$decoder = Complete-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Complete-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Complete-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$referenceLines = @($result.Lines | Where-Object { $_.Text -match '^\s*Reference\s+No(?:[.:：\s]|$)' } |
    ForEach-Object {
        @{ words = @($_.Words | ForEach-Object {
            $rect = $_.BoundingRect
            @{ text = $_.Text; bounds = @($rect.X, $rect.Y, $rect.Width, $rect.Height) }
        }) }
    })
$lines = @($result.Lines | ForEach-Object {
    $boxes = @($_.Words | ForEach-Object { $_.BoundingRect })
    if ($boxes.Count -gt 0) {
        $firstBox = $boxes[0]
        $lastBox = $boxes[-1]
        $width = $lastBox.X + $lastBox.Width - $firstBox.X
        @{ text = $_.Text; bounds = @($firstBox.X, $firstBox.Y, $width, $firstBox.Height) }
    }
})
[Console]::Write((ConvertTo-Json -InputObject @{
    text = ($result.Lines.Text -join [Environment]::NewLine)
    references = $referenceLines
    lines = $lines
} -Depth 6 -Compress))
"""


class WindowsOcrProvider:
    name = "Windows OCR"

    def process(self, image: Image.Image) -> ProviderTextResult:
        if sys.platform != "win32":
            raise OcrEngineUnavailableError()
        executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        command = b64encode(_WINDOWS_OCR.encode("utf-16-le")).decode("ascii")
        with BytesIO() as buffer:
            image.save(buffer, format="PNG")
            try:
                output = subprocess.run(
                    [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                    input=buffer.getvalue(), capture_output=True, timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except FileNotFoundError:
                raise OcrEngineUnavailableError() from None
            except (OSError, subprocess.TimeoutExpired):
                raise OcrFailedError() from None
        if output.returncode == 2:
            raise OcrEngineUnavailableError()
        if output.returncode != 0:
            raise OcrFailedError()
        try:
            parsed = json.loads(output.stdout)
            return ProviderTextResult(provider=self.name, text=parsed["text"].strip(),
                                      structured_content={"references": parsed["references"], "lines": parsed.get("lines", [])})
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise OcrFailedError() from exc
