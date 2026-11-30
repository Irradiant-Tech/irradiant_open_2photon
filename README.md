# Irradiant's Open Source Two Photon Lithography System

**Irradiant-2photon** is a galvo–galvo point-scan two-photon lithography tool.

This repository contains the lithography software stack that enables arbitrary voxel-level grayscale control through simple three-dimensional NumPy matrices.

## Software Features

This software stack enables 3D printing through synchronized multi-channel control of galvo positions, laser power, and stage motion. It includes:
- PyQt5 GUI for interactive control
- Support for multiple stage controllers:
  - Xeryon
  - Thorlabs PDXC2
  - Dover DOF-5
  - Mock controllers (no hardware required)
- Signal generation using National Instruments DAQ
- Joystick support for manual positioning

## Installation
See the [setup.md](docs/setup.md) for full, step-by-step setup instructions covering:
- Python installation and environment setup
- Driver installation
- Hardware detection
- config.py customization
- Stage limits and calibration

No source code modifications are required for standard operation.

## System Overview
![System Overview](docs/diagrams/system/system_overview_ps2.png)

The Irradiant-2photon software synchronizes:
- X/Y galvo scanning
- AOM power modulation
- Z-axis motion

A volume is printed by sequentially generating individual **XY frames**, rastering from **left to right along X** and then **top to bottom along Y**. Printing begins at the **bottom-most Z plane** and proceeds upward, layer by layer.

For more details on the software workflow and control signals sent to the hardware, see [software_overview.md](docs/software_overview.md)

## Input File Format
Irradiant-2photon uses a voxel-based lithography model in which print files are defined as three-dimensional NumPy arrays. Each voxel directly encodes the relative exposure dose applied at a specific spatial location within the print volume which enables arbitrary volumetric grayscale control.

### Array Semantics
Each element in the array corresponds to a single voxel in the printed volume:
```
matrix[x, y, z]
```
- X: Fast scan axis (galvo X)
- Y: Slow scan axis (galvo Y)
- Z: Layer index

### Exposure Dose Encoding
Array values encode the relative exposure dose at each voxel.
- Array values are interpreted as **normalized laser power fraction** in the range `[0, 1]`:
  - `0.0` maps to the first LUT voltage (0 V for a `(0, 0)` start)
  - `1.0` corresponds to 100% of the laser power
  - Values between `0.0` and `1.0` correspond to **linearly interpolated power fractions**

During printing, these normalized power values are converted to AOM voltages using the calibration LUT selected in the GUI. The LUT contains physical voltages in volts and is truncated at the first crossing of `VOLTAGE_AMPLITUDES["aom"]` in `config.py`, if reached. A voxel value of `1.0` uses that limit, or the LUT's last voltage if the entire LUT stays below it. See the Calibration section and [setup.md](docs/setup.md) for more details.

#### See [docs/examples](docs/examples/README.md) for input example files.

## Running the Software

From the project root, run the application:
```bash
python main.py
```

On startup, the software:
- Detects available hardware
- Initializes and homes all stages (or multiple axes, if applicable)
- Loads the previous session state
- Opens the main control GUI

## GUI Usage

The GUI is divided into the following sections:
- Print File
- Print Parameters
- Run / Stop Print
- Position Control
- Stage Minimap
- Laser Control
- Calibration

Each section is described below.

#### GUI Startup
On startup, a safety warning prompt will ask whether the sample holder has been removed. This prompt is included due to the physical dimensions of our setup, as shown below. Because of the height of the sample holder, there is a risk of collision with the objective when the stages move to their hardware limits during initialization. The prompt serves as a reminder to prevent this risk. If there is no possibility of collision between the sample holder and the objective in your setup, the prompt may be safely ignored.

![Startup Safety Warning](docs/diagrams/gui/startup_safety_warning.png)

![Sample Holder](docs/diagrams/gui/sample_holder.png)

#### 1. Print File

#### 1.1 Use Dense Matrix
A dense, uniform matrix using a single input value will be printed.
- Matrix X: number of pixels in the fast scan axis
- Matrix Y: number of pixels in the slow scan axis
- Matrix Z: number of layers
- Value (0-1): normalized laser power fraction
    - Values are clamped to `[0, 1]`. An all-zero matrix is skipped when the LUT starts at 0 V.
    - A value of `1.0` corresponds to **100% of the selected calibration's retained power range**.

#### 1.2 Use NumPy File
- Load a **1D, 2D, or 3D NumPy file (NPY or NPZ)** representing a voxelized print volume. Print parameters are defined in section 2 below.
  - For NPZ files, the matrix must be stored under the key defined by `NPZ_MATRIX_KEY` in config.py (defaulted to `"data"`).
- The array shape must be: `(matrix_x, matrix_y, matrix_z)`, corresponding to **X (fast axis), Y (slow axis), and Z (layers)**.
- When a numpy file is loaded, **Matrix X / Matrix Y / Matrix Z fields are ignored**, as the print dimensions are taken directly from the array shape.
- A 1D or 2D numpy file is promoted to 3D: `(n,)` becomes `(1, n, 1)`, `(n, m)` becomes `(n, m, 1)`.
- Example input files can be found in the [docs/examples](docs/examples/README.md) directory.

![Print File](docs/diagrams/gui/print_file.png)

### 2. Print Parameters

The following parameters are applied to the above print file:
- **Z Step (µm):** Distance the Z stage moves between layers, applied after each completed XY scan. **This is how the voxel spacing in Z is defined.**
- **Time per Pixel (µs):** Dwell time per pixel (output sample rate).
- **FOV X / FOV Y (µm):** Physical scan size in X and Y. **This is how the voxel spacing in X and Y is defined.**
  - `PrintItem.validate_print_params()` rejects X FOVs above `FOV_UPPER_LIMIT_V * GALVO_UM_PER_V["x"]` and Y FOVs above `2 * VOLTAGE_AMPLITUDES["y_galvo"] * GALVO_UM_PER_V["y"]`, using the limits and calibration in `config.py`.
  - `FOV_UPPER_LIMIT_V` is the full X voltage span centered on zero, before preacceleration. The Y amplitude is the maximum absolute voltage, so its full span is twice that value.
  - Scan preparation also checks the extended X FOV against `FOV_UPPER_LIMIT_V` and rejects scans whose calculated X clip magnitude, including scan extension and preacceleration, exceeds `VOLTAGE_AMPLITUDES["x_galvo"]`.
  - See [setup.md](docs/setup.md) for more details on FOV calibration 

![Printing Parameters](docs/diagrams/gui/printing_parameters.png)

### 3. Printing: Start Print

#### 3.1 Start Print
- Locks stage motion
- Turns off the laser if it was previously on
- Loads the selected matrix (dense or NumPy)
- Validates the selected AOM LUT and prepares its calibration tables; a valid LUT path is required for every print
- Starts the printing thread

#### 3.2 Stop Print
- This button can be pressed at anytime to safely stop the running print
- Returns the Z axis to its original starting position
- Releases the movement lock
- After completion or error:
  - Printing state is reset
  - GUI controls are re-enabled

### 4. Position Control
- **Current Position**: Displays current position X, Y, and Z (in µm), including active controller type
- **Set as Home**: Saves the current X/Y/Z position as the new home position for **Go Home** button and after prints complete
- **Move To**: Absolute motion in µm, moves each axis to the specified coordinate
- **Move By**: Relative motion in µm, applies an offset to the current position, resets to zero after execution
- **Go Home**: Moves all axes back to the stored home position

![Position Inputs](docs/diagrams/gui/position_inputs.png)

### 5. Stage Minimap
The minimap provides a real-time visualization of stage position:
- X/Y position shown as a red cross
- Z position shown using a vertical color bar
- Limits and grid spacing are derived from `STAGE_POSITION_LIMITS` in config.py

![Stage Minimap](docs/diagrams/gui/stage_minimap.png)

### 6. Laser Control

Laser: OFF / Laser: ON
- Toggles the AOM output between 0 V and `config.VOLTAGE_AMPLITUDES["aom"]`
- Disabled automatically while a print is running
- Uses the detected voltage backend

### 7. Calibration

#### 7.1 AOM LUT

Use **Load AOM LUT** to select a calibration CSV, or enter its path in the **AOM LUT** field.

The CSV must have a header row followed by at least two data rows with exactly two columns:

- Column 1: laser power in any consistent units (such as mW), non-negative and strictly increasing.
- Column 2: physical AOM voltage in volts, non-negative; decreasing voltages give a warning.
- All values must be finite, and the first voltage must be below `config.VOLTAGE_AMPLITUDES["aom"]`.
- `(0, 0)` start recommended. Otherwise, 0% maps to the first LUT voltage, and blank lines or frames will not be skipped. Produces a warning if LUT does not start with `(0,0)`.
- A LUT that stays below `config.VOLTAGE_AMPLITUDES["aom"]` is accepted, with its last row defining 100% power.

See the [setup.md AOM power scaling](docs/setup.md#aom-power-scaling) section for more details.

An example LUT measured on the reference system is provided in [print_preprocessing/calibration_files/aom_voltage_lut_example.csv](print_preprocessing/calibration_files/aom_voltage_lut_example.csv).

#### 7.2 Flat-field Correction (Optional)

Check **Flat-Field Calibration** to enable its path field and select a calibration file or enter its path.

- Use a 2D NumPy matrix (`.npy` or `.npz`) ordered as `[x, y]` (fast axis, slow axis). For NPZ files, use the `NPZ_MATRIX_KEY` key from `config.py` (default: `"data"`).
- A factor of `1` leaves power unchanged; factors below or above `1` decrease or increase it. Corrected values are clamped to [0, 1].
- Enter **Flat-field FOV X / Y (µm)** for the field over which the calibration was measured. 
- For smaller print FOVs, the corresponding centered region is linearly resampled to the print's XY dimensions and applied to every Z layer.

An example is provided in [flat_field_300umFOV_example.npy](print_preprocessing/calibration_files/flat_field_300umFOV_example.npy). This 300x300 matrix represents a **300 µm × 300 µm square FOV**. When using this example, set both **Flat-field FOV X** and **Flat-field FOV Y** to **300 µm**.

### 8. Joystick Support (Optional)
If a joystick is connected, it is enabled automatically.
- Movements:

| Control | Action |
|---------|--------|
| Left Stick: Axis 0 | X motion |
| Left Stick: Axis 1 | Y motion |
| Right Stick: Axis 4 | Z motion |
| Button 0 | Toggle laser |
| Button 1 | Start / stop print |
| Button 5 (hold) | Fine control mode |

Joystick input is ignored while a print is running.

## Test Scripts

### `tools/aom_set_power_test.py`

This test script allows manually sending a fixed analog voltage to the configured AOM DAQ channel. It uses `AOM_VOLTAGE_RANGE`, from 0 to `VOLTAGE_AMPLITUDES["aom"]`, as defined in `config.py`. This script can be used when testing and aligning the laser through the AOM.

To run:
```bash
python tools/aom_set_power_test.py
```

### `tools/set_voltage_all_channels.py`

This test script allows manually sending a fixed analog voltage to all output channels on the DAQ. It's currently configured to use the voltage amplitudes and channels as defined in `config.py`.

To run:
```bash
python tools/set_voltage_all_channels.py
```

## Contributing

We welcome contributions to Irradiant-2photon, including software, hardware, and system design improvements.

Please see [CONTRIBUTING.md](CONTRIBUTING.md) for detailed guidelines.


## Citation

If you use this software or system design in academic work, please cite our SPIE proceedings paper:

> Shabahang, S., Cao, Z., Jain, A., Ahmad, S. I., Bolotskaya, E., Gavronskiy, L., Chin, C., Yavuz, B. E., Sullivan, P. A., Costello, J., & Prisament, J. M. (2026). A low-cost, open-access two-photon lithography tool. In *Advanced Fabrication Technologies for Micro/Nano Optics and Photonics XIX* (Vol. 13899, pp. 33–39). SPIE.

- **Published proceedings:** [DOI 10.1117/12.3079209](https://doi.org/10.1117/12.3079209) — SPIE Digital Library (canonical citation target; full text may require institutional access or purchase).
- **Author-posted copy:** [ResearchGate](https://www.researchgate.net/publication/399865523_A_low-cost_open-access_two-photon_lithography_tool) — same conference paper, available without paywall for readers who cannot access SPIE.