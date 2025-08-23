"""Global settings and colour palette."""
from pathlib import Path

# Package root
ROOT = Path(__file__).resolve().parent

# Fixed BGR palette (index → colour)
COLORS = [
    (  0,   0, 255),  # red
    (  0, 255,   0),  # green
    (  0, 128, 255),  # orange
    (255,   0,   0),  # blue
    (128,   0, 255),  # purple
    (  0, 255, 255),  # yellow
    (255, 128,   0),  # teal
    (255,   0, 255),  # magenta
]

# Confidence slider defaults
DEFAULT_CONF_THRESH   = 0.30   # 30 %
CONF_SLIDER_MIN       = 0       # percent
CONF_SLIDER_MAX       = 100
CONF_SLIDER_STEP      = 5

# Inference & model paths (override via CLI/GUI)
DEFAULT_ONNX_MODEL = ROOT / "models" / "spt_detector.onnx"
IMG_SIZE           = (640, 640)     # network input resolution
SUPPORTED_EXTS = {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}
