# rectangle_detector.py
import numpy as np
import os
import cv2
import logging
import threading

# Try to import from current directory
try:
    from model import DetectorModel
    from utils import letterbox, non_max_suppression
except ImportError:
    # If that fails, try relative import
    from .model import DetectorModel
    from .utils import letterbox, non_max_suppression

# Configure logging
logger = logging.getLogger(__name__)

class ONNXInferenceError(Exception):
    """Custom exception for inference errors"""
    pass

class RectangleDetector:
    """Encapsulates rectangle detection functionality with thread safety"""
    def __init__(self, model_path=None, img_size=640, conf_thres=0.3, iou_thres=0.45):
        """
        Initialize detector with model and thresholds
        Args:
            model_path: Path to ONNX model
            img_size: Input image size (square)
            conf_thres: Confidence threshold
            iou_thres: IoU threshold for NMS
        """
        self.model_path = model_path
        self.img_size = img_size
        self.conf_thres = conf_thres
        self.iou_thres = iou_thres
        self.lock = threading.Lock()  # For thread safety
        
        # Initialize model
        if self.model_path and os.path.exists(self.model_path):
            try:
                self.model = DetectorModel(
                    onnx_path=model_path,
                    img_size=img_size
                )
                logger.info(f"Loaded ONNX model: {model_path}")
            except Exception as e:
                logger.error(f"Failed to load ONNX model: {str(e)}")
                raise ONNXInferenceError(f"Model loading failed: {str(e)}")
        else:
            raise ONNXInferenceError(f"Model file not found: {model_path}")
    
    def detect(self, image_path):
        """Run detection pipeline on an image"""
        try:
            with self.lock:  # Ensure thread-safe access
                # Read image
                img_bgr = cv2.imread(image_path)
                if img_bgr is None:
                    raise ONNXInferenceError(f"Could not read image: {image_path}")
                
                # Get original dimensions
                orig_h, orig_w = img_bgr.shape[:2]
                
                # Preprocess with letterbox
                canvas, scale, left, top = letterbox(
                    img_bgr, 
                    new_shape=(self.img_size, self.img_size)
                )
                
                # Run inference
                pred = self.model(canvas)
                
                # Apply NMS
                detections = non_max_suppression(
                    pred, 
                    conf_thres=self.conf_thres, 
                    iou_thres=self.iou_thres
                )
                
                # If no detections, return empty array
                if len(detections) == 0:
                    return np.empty((0, 6))
                
                # Extract components
                cx = detections[:, 0]
                cy = detections[:, 1]
                w = detections[:, 2]
                h = detections[:, 3]
                scores = detections[:, 4]
                class_ids = detections[:, 5]
                
                # Convert from [cx, cy, w, h] to [x1, y1, x2, y2] in canvas coordinates
                x1 = cx - w/2
                y1 = cy - h/2
                x2 = cx + w/2
                y2 = cy + h/2
                
                # Convert to original image coordinates
                x1 = (x1 - left) / scale
                y1 = (y1 - top) / scale
                x2 = (x2 - left) / scale
                y2 = (y2 - top) / scale
                
                # Clip to image boundaries
                x1 = np.clip(x1, 0, orig_w)
                y1 = np.clip(y1, 0, orig_h)
                x2 = np.clip(x2, 0, orig_w)
                y2 = np.clip(y2, 0, orig_h)
                
                # Form the new detections array [x1, y1, x2, y2, score, class_id]
                return np.column_stack([x1, y1, x2, y2, scores, class_ids])
                
        except Exception as e:
            logger.error(f"Detection failed: {str(e)}", exc_info=True)
            raise ONNXInferenceError(f"Detection failed: {str(e)}")