# Examples Files

## 1. 2D Irradiant Technologies logo with a diffraction grating (binary - 0s and 1s)

- Path: [IRT.npy](IRT.npy)
- Size: (X, Y, Z) = (2048, 2048, 1)
- Recommended Print FOV: X = 500 µm, Y = 500 µm

3D view (left) with gray slice plane and XY slice (right):
![IRT Logo](../diagrams/examples/IRT.jpg)

## 2. 3D Massachusetts state map (binary - 0s and 1s)

- Path: [MA_state_map.npy](MA_state_map.npy)
- Size: (X, Y, Z) = (600, 600, 29)
- Recommended Print FOV: X = 400 µm, Y = 400 µm
- Recommended Z step: 1.5 µm

3D view (left) with gray slice plane and XY slice (right):
![MA map](../diagrams/examples/MA_state_map.jpg)

## 3. 2D Circular gradient matrix (grayscale)

- Path: [gradient_circular.npy](gradient_circular.npy)
- Size: (X, Y, Z) = (1300, 1300, 1)
- Recommended Print FOV: X = 400 µm, Y = 400 µm

3D view (left) with gray slice plane and XY slice (right):
![Circular gradient](../diagrams/examples/gradient_circular.jpg)

## 4. AOM calibration LUT

- Path: [aom_voltage_lut_example.csv](../../print_preprocessing/calibration_files/aom_voltage_lut_example.csv)
- Columns: power (W), AOM voltage (V)
- Measured on the reference system; select it with **Load AOM LUT** in the GUI or regenerate it for your AOM.

## 5. Flat-field correction example

- Path: [flat_field_300umFOV_example.npy](../../print_preprocessing/calibration_files/flat_field_300umFOV_example.npy)
- Size: (X, Y) = (300, 300)
- Example circular gradient: `0.9` at the center, increasing to `1.0` at the outside.
- The example represents a **300 µm × 300 µm square FOV**. Enable **Flat-Field Calibration**, select this file, and set both **Flat-field FOV X** and **Flat-field FOV Y** to **300 µm**.


