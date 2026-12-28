from typing import Any

import numpy as np
from PIL import Image

from customs_ai.vision.errors import OcrEngineUnavailableError, OcrFailedError
from customs_ai.vision.models import ProviderTextResult


class RapidOcrProvider:
    """Lazy RapidOCR 3.x adapter. The engine is created once and then reused."""

    def __init__(self, engine: Any | None = None) -> None:
        self._engine = engine

    def _get_engine(self):
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr import RapidOCR
        except ImportError as exc:  # pragma: no cover - installation guard
            raise OcrEngineUnavailableError() from exc
        try:
            # Each model creates its own thread pool. Keep local scans responsive.
            self._engine = RapidOCR(params={
                "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            })
        except Exception as exc:  # pragma: no cover - provider guard
            raise OcrEngineUnavailableError() from exc
        return self._engine

    def process(self, image: Image.Image) -> ProviderTextResult:
        return self._read(image, isolated_line=False)

    def process_line(self, image: Image.Image) -> ProviderTextResult:
        """Recognize a source region that already isolates one text line."""
        return self._read(image, isolated_line=True)

    def _read(self, image: Image.Image, *, isolated_line: bool) -> ProviderTextResult:
        try:
            engine = self._get_engine()
            pixels = np.asarray(image.convert("RGB"))
            if isolated_line:
                original_options = {"use_det": engine.use_det, "use_cls": engine.use_cls}
                try:
                    result = engine(pixels, use_det=False, use_cls=False)
                finally:
                    engine.update_params(**original_options)
            else:
                result = engine(pixels)
            txts = getattr(result, "txts", None)
            scores = getattr(result, "scores", None)
            if not txts:
                return ProviderTextResult(provider="RapidOCR", text="", confidence=None)

            text = "\n".join(str(value) for value in txts if str(value).strip())
            confidence = None
            if scores:
                values = [float(score) for score in scores if score is not None]
                if values:
                    confidence = max(0.0, min(1.0, sum(values) / len(values)))
            positions = []
            boxes = getattr(result, "boxes", None)
            if not isolated_line and boxes is not None and len(boxes) == len(txts):
                for line, box in zip(txts, boxes, strict=True):
                    points = np.asarray(box)
                    if points.shape != (4, 2) or not np.isfinite(points).all():
                        continue
                    x, y = points.min(axis=0)
                    right, bottom = points.max(axis=0)
                    positions.append({"text": str(line), "bounds": list(map(float, (x, y, right - x, bottom - y)))})
            return ProviderTextResult(
                provider="RapidOCR",
                text=text,
                confidence=confidence,
                structured_content={"lines": positions} if positions else None,
            )
        except (OcrEngineUnavailableError, OcrFailedError):
            raise
        except Exception as exc:
            raise OcrFailedError() from exc
