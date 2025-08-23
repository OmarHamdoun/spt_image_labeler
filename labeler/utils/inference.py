import numpy as np
import logging
from django.core.exceptions import ValidationError
from ..models import Annotation, Label
from .rectangle_detector import RectangleDetector, ONNXInferenceError

# Configure logging
logger = logging.getLogger(__name__)

def run_rectangle_detection(image_obj, conf_th=0.3):
    """
    Run object detection using ONLY project-defined labels.
    Args:
        image_obj: Image model instance
        conf_th: Confidence threshold
    Returns:
        Tuple: (success: bool, detections: int, message: str)
    """
    project = image_obj.project
    if not project.onnx_model:
        return False, 0, "No ONNX model configured for this project"
    
    # Get all project labels ordered by ID
    project_labels = list(project.labels.all().order_by('id'))
    if not project_labels:
        return False, 0, "No labels defined in project"
    
    # Create label mapping dictionary
    label_mapping = {i: label for i, label in enumerate(project_labels)}
    
    # Invert the class mapping to fix inverted class issue
    inverted_mapping = {v.id: k for k, v in enumerate(project_labels)}
    
    try:
        # Initialize detector
        detector = RectangleDetector(
            model_path=project.onnx_model.path,
            conf_thres=conf_th
        )
        # Run detection
        detections = detector.detect(image_obj.image.path)
        
        # Create annotations
        created = 0
        for det in detections:
            if len(det) < 6:
                continue  # Skip invalid detections
                
            x1, y1, x2, y2, score, class_id = det[:6]
            class_id = int(class_id)
            
            # Apply inverse mapping to fix class inversion
            inverted_id = inverted_mapping.get(class_id, class_id)

            # 🔄 Hard flip logic for Positive ↔ Negative (first two labels)
            if len(project_labels) == 2:
                if inverted_id == 0:
                    inverted_id = 1
                elif inverted_id == 1:
                    inverted_id = 0
            
            # Only use labels that exist in the project
            if 0 <= inverted_id < len(project_labels):
                label = label_mapping[inverted_id]
                
                try:
                    Annotation.objects.create(
                        image=image_obj,
                        label=label,
                        x=float(x1),
                        y=float(y1),
                        width=float(x2 - x1),
                        height=float(y2 - y1),
                        confidence=float(score),
                        is_manual=False
                    )
                    created += 1
                except Exception as e:
                    logger.error(f"Failed to create annotation: {str(e)}")
                    continue
        
        # Update image status
        image_obj.is_annotated = created > 0
        image_obj.is_manually_labeled = False
        image_obj.save(update_fields=['is_annotated', 'is_manually_labeled'])
        
        logger.info(f"Created {created} detections for image {image_obj.id}")
        return True, created, f"Successfully created {created} detections"
    
    except ONNXInferenceError as e:
        logger.error(f"Inference failed: {str(e)}")
        return False, 0, str(e)
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}", exc_info=True)
        return False, 0, f"Unexpected error: {str(e)}"

def compare_annotations(image_obj, iou_threshold=0.5):
    """
    Compare manual and auto-detected annotations for an image.
    Args:
        image_obj: Image model instance
        iou_threshold: IoU threshold to consider a match
    Returns:
        dict: Comparison results with various metrics
    """
    manual_anns = image_obj.annotations.filter(is_manual=True)
    auto_anns = image_obj.annotations.filter(is_manual=False)
    
    # Convert to numpy arrays for easier comparison
    manual_boxes = np.array([(ann.x, ann.y, ann.width, ann.height) for ann in manual_anns])
    auto_boxes = np.array([(ann.x, ann.y, ann.width, ann.height) for ann in auto_anns])
    
    # Initialize counters
    matches = 0
    false_positives = 0
    false_negatives = 0
    
    # For each manual annotation, find the closest auto annotation
    for m_box in manual_boxes:
        found_match = False
        for a_box in auto_boxes:
            # Calculate IoU (Intersection over Union)
            iou = calculate_iou(m_box, a_box)
            if iou > iou_threshold:
                matches += 1
                found_match = True
                break
        if not found_match:
            false_negatives += 1
    
    # False positives are auto annotations not matched to any manual annotation
    false_positives = len(auto_boxes) - matches
    
    # Calculate match percentage
    total_manual = len(manual_boxes)
    match_percentage = (matches / total_manual * 100) if total_manual > 0 else 0
    
    return {
        'match_percentage': match_percentage,
        'false_positives': false_positives,
        'false_negatives': false_negatives,
        'total_manual': total_manual,
        'total_auto': len(auto_boxes),
        'matches': matches,
        'iou_threshold': iou_threshold
    }

def calculate_iou(box1, box2):
    """
    Calculate Intersection over Union (IoU) between two boxes.
    Each box is (x, y, width, height)
    """
    # Convert to (x1, y1, x2, y2)
    box1 = [box1[0], box1[1], box1[0] + box1[2], box1[1] + box1[3]]
    box2 = [box2[0], box2[1], box2[0] + box2[2], box2[1] + box2[3]]
    
    # Calculate intersection area
    x_left = max(box1[0], box2[0])
    y_top = max(box1[1], box2[1])
    x_right = min(box1[2], box2[2])
    y_bottom = min(box1[3], box2[3])
    
    if x_right < x_left or y_bottom < y_top:
        return 0.0
    
    intersection_area = (x_right - x_left) * (y_bottom - y_top)
    
    # Calculate union area
    box1_area = (box1[2] - box1[0]) * (box1[3] - box1[1])
    box2_area = (box2[2] - box2[0]) * (box2[3] - box2[1])
    union_area = box1_area + box2_area - intersection_area
    
    return intersection_area / union_area
