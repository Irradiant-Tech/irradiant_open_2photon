import numpy as np
from scipy.ndimage import map_coordinates

from print_data.load_data import load_matrix_from_path


class FFCalibrator:

    def __init__(self, calibration_file: str, fov_x: float, fov_y: float):
        for fov in (fov_x, fov_y):
            if not np.isfinite(fov) or fov <= 0:
                raise ValueError(
                    "Flat-field calibration FOV X and Y must be finite and greater than 0 µm."
                )
        ff_matrix = load_matrix_from_path(calibration_file)
        if ff_matrix.ndim != 3 or ff_matrix.shape[2] != 1:
            raise ValueError("Flat-field calibration matrix must be 2D.")
        self.ff_matrix = ff_matrix[:, :, 0]
        if not np.all(np.isfinite(self.ff_matrix)) or np.any(self.ff_matrix < 0):
            raise ValueError(
                "Flat-field calibration matrix must contain only non-negative finite values."
            )
        self.fov_x = fov_x
        self.fov_y = fov_y

    def validate_print_fov(self, print_fov_x: float, print_fov_y: float) -> None:
        """Reject prints with FOVs outside the flat-field calibration FOV."""
        for axis, print_fov, calibration_fov in (
            ("X", print_fov_x, self.fov_x),
            ("Y", print_fov_y, self.fov_y),
        ):
            if print_fov / calibration_fov > 1:
                raise ValueError(
                    f"Print FOV {axis} ({print_fov} µm) exceeds flat-field calibration FOV {axis} ({calibration_fov} µm)."
                )

    def apply(
        self,
        matrix: np.ndarray,
        print_fov_x: float,
        print_fov_y: float,
        samples_per_value: int,
    ) -> None:
        """Multiply a 3D power matrix in place by the centered calibration crop.

        `samples_per_value` is the number of output samples per input pixel.
        """
        self.validate_print_fov(print_fov_x, print_fov_y)
        nx, ny = matrix.shape[:2]
        nx_ff, ny_ff = self.ff_matrix.shape

        # Map print scan positions to calibration coordinates using the centered FOV ratios
        # Use the center of each pixel's held galvo samples. When samples_per_value=1,
        # this reduces to linspace(-0.5, 0.5, nx), placing first and last pixels at FOV endpoints.
        centered_scan_pos_x = (
            np.arange(nx) * samples_per_value + (samples_per_value - 1) / 2
        ) / max(nx * samples_per_value - 1, 1) - 0.5
        centered_scan_pos_y = np.linspace(-0.5, 0.5, ny)
        x = (nx_ff - 1) * (0.5 + centered_scan_pos_x * print_fov_x / self.fov_x)
        y = (ny_ff - 1) * (0.5 + centered_scan_pos_y * print_fov_y / self.fov_y)

        # map_coordinates supports FP32 and FP64, but not FP16.
        xx, yy = np.meshgrid(x, y, indexing="ij", copy=False)
        scaled = map_coordinates(self.ff_matrix, (xx, yy), order=1, mode="nearest")
        matrix *= scaled.astype(matrix.dtype)[:, :, np.newaxis]
        del scaled

        clipped = np.count_nonzero(matrix > 1)
        if clipped:
            print(
                f"   [WARNING] Flat-field correction pushes {clipped} voxels above full power; they will be clipped to 1."
            )
