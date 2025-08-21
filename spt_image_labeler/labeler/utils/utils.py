# spt_labeler/utils.py
from __future__ import annotations
import cv2
import numpy as np

__all__ = ["midpoint", "letterbox", "non_max_suppression"]

# --------------------------------------------------------------------- #
def midpoint(ptA, ptB):
    return ((ptA[0] + ptB[0]) * 0.5, (ptA[1] + ptB[1]) * 0.5)


def letterbox(img, new_shape=(640, 640), color=(114, 114, 114)):
    h, w = img.shape[:2]
    scale = min(new_shape[0] / h, new_shape[1] / w)
    nh, nw = int(h * scale), int(w * scale)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((*new_shape, 3), color, dtype=np.uint8)
    top, left = (new_shape[0] - nh) // 2, (new_shape[1] - nw) // 2
    canvas[top : top + nh, left : left + nw] = resized
    return canvas, scale, left, top


# --------------------------------------------------------------------- #
def non_max_suppression(pred, conf_thres=0.25, iou_thres=0.45):
    boxes, scores, clss = None, None, None
    if pred.shape[1] == 39:
        boxes, scores, clss = pred[:, :4], pred[:, 4], pred[:, 5:7]
        objectness = scores # pred[:, 4:5]                    # shape: (25200, 1)
        class_scores = clss # pred[:, 5:7]                  # shape: (25200, 2)
        confidences = np.expand_dims(objectness, -1) * class_scores      # shape: (25200, 2)

        # Get the class with max confidence
        class_ids = np.argmax(confidences, axis=1)   # shape: (25200,)
        max_confidences = np.max(confidences, axis=1)
        scores = max_confidences
        clss=class_ids
    else:#38
        boxes, scores, clss = pred[:, :4], pred[:, 4], pred[:, 5]

    # Filter by confidence threshold
    keep = scores >= conf_thres
    boxes, scores, clss = boxes[keep], scores[keep], clss[keep]
    if not len(boxes):
        return np.empty((0, 6))

    # Convert from [cx, cy, w, h] to [x, y, w, h] (for OpenCV NMS)
    boxes_xywh = boxes.copy()
    boxes_xywh[:, 0] = boxes[:, 0] - boxes[:, 2] / 2  # x
    boxes_xywh[:, 1] = boxes[:, 1] - boxes[:, 3] / 2  # y
    boxes_xywh[:, 2] = boxes[:, 2]  # w
    boxes_xywh[:, 3] = boxes[:, 3]  # h

    boxes_list = boxes_xywh.tolist()
    scores_list = scores.tolist()

    idxs = cv2.dnn.NMSBoxes(boxes_list, scores_list, float(conf_thres), float(iou_thres))
    if len(idxs) == 0:
        return np.empty((0, 6))
    idxs = np.array(idxs).flatten()

    return np.concatenate([boxes[idxs], scores[idxs, None], clss[idxs, None]], axis=1)
