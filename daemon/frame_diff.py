from typing import Optional

import cv2
import numpy as np


def compute_frame_fingerprint(image: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """Compute a compact 64x64 grayscale uint8 fingerprint for fast frame diffing."""
    if image is None or getattr(image, "size", 0) == 0:
        return None
    if image.ndim == 3:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    elif image.ndim == 2:
        gray = image
    else:
        return None
    return cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)


def is_frame_unchanged(
    prev_fp: Optional[np.ndarray],
    curr_fp: Optional[np.ndarray],
    threshold: float = 1.5,
) -> bool:
    """Return True when two frame fingerprints differ by less than the pixel threshold."""
    if prev_fp is None or curr_fp is None:
        return False
    if prev_fp.shape != curr_fp.shape:
        return False
    diff = float(np.mean(np.abs(curr_fp.astype(np.int16) - prev_fp.astype(np.int16))))
    return diff < threshold

