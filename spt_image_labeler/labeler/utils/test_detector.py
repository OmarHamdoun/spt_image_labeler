# test_detector.py
import numpy as np
import cv2
import os
import sys
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)

# Add current directory to Python path
sys.path.insert(0, os.path.dirname(__file__))

from rectangle_detector import RectangleDetector, ONNXInferenceError

def visualize_detections(image_path, detections):
    # Load image
    img = cv2.imread(image_path)
    if img is None:
        print(f"Error: Could not load image {image_path}")
        return
    
    print(f"Image dimensions: {img.shape}")
    
    # Draw each detection
    for det in detections:
        if len(det) < 6:
            continue
            
        x1, y1, x2, y2, score, class_id = det[:6]
        x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
        
        print(f"Drawing box: ({x1}, {y1}) - ({x2}, {y2})")
        
        # Draw rectangle
        cv2.rectangle(img, (x1, y1), (x2, y2), (0, 255, 0), 2)
        
        # Draw label
        label = f"Class {int(class_id)}: {score:.2f}"
        cv2.putText(img, label, (x1, y1-10), 
                   cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0,255,0), 2)
    
    # Show results
    cv2.imshow('Detections', img)
    cv2.waitKey(0)
    cv2.destroyAllWindows()

if __name__ == "__main__":
    # Configuration - UPDATE THESE PATHS!
    MODEL_PATH = "spt_detector.onnx"  # Replace with your actual model path
    IMAGE_PATH = "image (9).jpg"   # Replace with your actual image path
    
    print(f"Using model: {MODEL_PATH}")
    print(f"Processing image: {IMAGE_PATH}")
    
    # Initialize detector
    detector = RectangleDetector(
        model_path=MODEL_PATH,
        img_size=640,
        conf_thres=0.3,
        iou_thres=0.45
    )
    
    try:
        # Run detection
        detections = detector.detect(IMAGE_PATH)
        
        # Print results
        print(f"Found {len(detections)} detections:")
        for i, det in enumerate(detections):
            print(f"Detection {i}: {det}")
        
        # Visualize results if we have detections
        if len(detections) > 0:
            visualize_detections(IMAGE_PATH, detections)
        else:
            print("No detections found")
        
    except ONNXInferenceError as e:
        print(f"Detection failed: {e}")
    except Exception as e:
        print(f"Unexpected error: {e}")