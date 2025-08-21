# model.py
"""Light wrapper around onnxruntime for one‑shot inference."""
from pathlib import Path
import numpy as np
import onnxruntime as ort
import cv2

__all__ = ["DetectorModel"]

class DetectorModel:
    def __init__(self, onnx_path: str | Path, providers=None, img_size=640):
        """
        Initialize the detector model
        Args:
            onnx_path: Path to ONNX model
            providers: List of execution providers
            img_size: Input image size
        """
        self.path = Path(onnx_path)
        self.img_size = img_size
        providers = providers or ["CPUExecutionProvider"]
        self.session = ort.InferenceSession(str(self.path), providers=providers)
        self.input_name = self.session.get_inputs()[0].name

    def __call__(self, img_bgr: np.ndarray) -> np.ndarray:
        img = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        img = np.transpose(img, (2, 0, 1))[None]  # BCHW
        return self.session.run(None, {self.input_name: img})[0].squeeze(0)