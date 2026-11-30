from collections.abc import Sequence

import numpy as np
from numpy.typing import DTypeLike

from config import CHANNEL_ORDER

AOM_OFF_PAD_VALUES = [0 if ch == "aom" else None for ch in CHANNEL_ORDER]


def pad_and_stack_signals(
    signals: list[np.ndarray],
    pad: int,
    dtype: DTypeLike,
    pad_values: Sequence[float | None] | None = None,
) -> np.ndarray:
    """Stack signals into dtype and pad with specified values or final samples when None."""
    if pad_values is None:
        pad_values = [None] * len(signals)
    if len(pad_values) != len(signals):
        raise ValueError("There should be one pad value per signal.")

    num_samples = len(signals[0])
    output = np.empty((len(signals), num_samples + pad), dtype=dtype)
    np.stack(signals, out=output[:, :num_samples])
    if pad:
        values = [
            signal[-1] if value is None else value
            for signal, value in zip(signals, pad_values)
        ]
        output[:, num_samples:] = np.asarray(values, dtype=output.dtype)[:, None]
    return output
