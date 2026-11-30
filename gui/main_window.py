import json
import os

import matplotlib

matplotlib.use("Qt5Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.cm import ScalarMappable
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.ticker import AutoMinorLocator, MaxNLocator
from PyQt5.QtCore import QMutex, Qt, QTimer
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config import (
    DEFAULT_PRINT_FILE_PARAMS,
    DEFAULT_PRINT_PARAMS,
    FOV_UPPER_LIMIT_V,
    GALVO_UM_PER_V,
    GUI_CONFIG,
    STAGE_POSITION_LIMITS,
    STATE_FILE,
    SWAP_SAMPLE_POSITION,
    THREADING_CONFIG,
    VOLTAGE_AMPLITUDES,
    XERYON_CONFIG,
)
from hardware.joystick import JoystickThread
from hardware.stage.dover_controller import DoverController, shutdown_motion_synergy_api
from hardware.stage.stage import create_stage_controllers
from hardware.voltage_device.voltage_devices import get_voltage_device
from print_data.print_item import PrintItem
from print_preprocessing.aom_voltage import AOMCalibrator
from print_preprocessing.flat_field import FFCalibrator
from print_preprocessing.scan_params import ScanParams
from printing.job_thread import LaserThread, PointscanThread


class IntegratedGUI(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.movement_lock = QMutex()
        self.is_printing = False
        self.pointscan_thread = None
        self.laser_thread = None
        self.state_file = STATE_FILE
        self.initial_z_pos = 0
        self.swap_return_position = None
        self.voltage_device, _ = get_voltage_device()

        # Build and home the stage controllers (Xeryon > PDXC2 > Dover > Mock).
        # The GUI<->hardware axis swap is resolved centrally and returned as axis_map.
        (
            self.x_controller,
            self.y_controller,
            self.z_controller,
            self.axis_map,
        ) = create_stage_controllers()

        self.controllers = [self.x_controller, self.y_controller, self.z_controller]
        reference_pos = XERYON_CONFIG["reference_position"]
        self.home_x = reference_pos[self.axis_map["X"]]
        self.home_y = reference_pos[self.axis_map["Y"]]
        self.home_z = reference_pos[self.axis_map["Z"]]

        self.initUI()
        self.loadState()
        self.initJoystickThread()

        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.updatePosition)
        self.update_timer.start(THREADING_CONFIG["position_update_interval_ms"])

        self.position_save_timer = QTimer()
        self.position_save_timer.timeout.connect(self.saveState)
        self.position_save_timer.start(THREADING_CONFIG["state_save_interval_ms"])
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def initUI(self) -> None:
        self.setWindowTitle(GUI_CONFIG["window_title"])
        self.setGeometry(*GUI_CONFIG["window_geometry"])
        self.setMinimumWidth(900)
        self.setWindowIcon(QIcon(GUI_CONFIG["window_icon"]))

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QScrollArea.NoFrame)
        self.setCentralWidget(scroll_area)
        scroll_area.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        central_widget = QWidget()
        layout = QVBoxLayout(central_widget)
        scroll_area.setWidget(central_widget)

        file_group = QGroupBox("Print File")
        file_group.setStyleSheet(GUI_CONFIG["group_box_style"])
        file_layout = QFormLayout()

        matrix_type_group = QButtonGroup(self)
        self.dense_radio = QRadioButton("Use Dense Matrix")
        self.npy_radio = QRadioButton("Use NumPy (NPY or NPZ)")
        matrix_type_group.addButton(self.dense_radio)
        matrix_type_group.addButton(self.npy_radio)
        self.dense_radio.setChecked(True)
        matrix_type_group.buttonClicked.connect(self.onMatrixTypeChanged)
        file_layout.addRow(self.dense_radio)

        matrix_layout = QHBoxLayout()
        self.matrix_x_input = QLineEdit(str(DEFAULT_PRINT_FILE_PARAMS["matrix_x"]))
        self.matrix_y_input = QLineEdit(str(DEFAULT_PRINT_FILE_PARAMS["matrix_y"]))
        self.matrix_z_input = QLineEdit(str(DEFAULT_PRINT_FILE_PARAMS["matrix_z"]))
        self.dense_matrix_value_input = QLineEdit(
            str(DEFAULT_PRINT_FILE_PARAMS["dense_matrix_value"])
        )
        matrix_layout.addWidget(QLabel("Matrix X (Fast Axis):", self))
        matrix_layout.addWidget(self.matrix_x_input)
        matrix_layout.addWidget(QLabel("Matrix Y (Slow Axis):", self))
        matrix_layout.addWidget(self.matrix_y_input)
        matrix_layout.addWidget(QLabel("Matrix Z:", self))
        matrix_layout.addWidget(self.matrix_z_input)
        matrix_layout.addWidget(QLabel("Value (0-1):", self))
        matrix_layout.addWidget(self.dense_matrix_value_input)
        file_layout.addRow(matrix_layout)

        file_layout.addRow(self.npy_radio)

        npy_layout = QHBoxLayout()
        self.npy_path_input = QLineEdit()
        self.npy_path_input.setEnabled(False)
        self.load_npy_button = QPushButton("Load NumPy")
        self.load_npy_button.clicked.connect(self.loadNPYFile)
        self.load_npy_button.setEnabled(False)
        npy_layout.addWidget(self.npy_path_input)
        npy_layout.addWidget(self.load_npy_button)
        file_layout.addRow("NumPy file:", npy_layout)

        file_group.setLayout(file_layout)
        layout.addWidget(file_group)

        params_group = QGroupBox("Print Parameters")
        params_group.setStyleSheet(GUI_CONFIG["group_box_style"])
        params_layout = QFormLayout()

        self.z_step_input = QLineEdit(str(DEFAULT_PRINT_PARAMS["z_step"]))
        params_layout.addRow("Z Step (µm):", self.z_step_input)

        self.time_per_pixel_input = QLineEdit(
            str(DEFAULT_PRINT_PARAMS["time_per_pixel"])
        )
        params_layout.addRow("Time per Pixel (µs):", self.time_per_pixel_input)

        self.fov_x_input = QLineEdit(str(DEFAULT_PRINT_PARAMS["fov_x"]))
        params_layout.addRow("FOV X (µm):", self.fov_x_input)

        self.fov_y_input = QLineEdit(str(DEFAULT_PRINT_PARAMS["fov_y"]))
        params_layout.addRow("FOV Y (µm):", self.fov_y_input)

        max_fov_x = FOV_UPPER_LIMIT_V * GALVO_UM_PER_V["x"]
        max_fov_y = 2 * VOLTAGE_AMPLITUDES["y_galvo"] * GALVO_UM_PER_V["y"]
        max_fov_label = QLabel(
            f"Max Active FOV: X = {max_fov_x:.2f} µm, Y = {max_fov_y:.2f} µm"
        )
        max_fov_label.setStyleSheet("color: gray;")
        params_layout.addRow(max_fov_label)

        self.xraster_widget = QWidget()
        xraster_layout = QHBoxLayout()

        self.xraster_default_rate = QRadioButton("1 / Time per Pixel")
        self.xraster_custom_rate = QRadioButton("Custom")
        use_custom = (
            DEFAULT_PRINT_PARAMS["use_custom_xraster_rate"]
            and self.voltage_device is not None
        )
        self.xraster_custom_rate.setEnabled(self.voltage_device is not None)
        self.xraster_default_rate.setChecked(not use_custom)
        self.xraster_custom_rate.setChecked(use_custom)

        self.xraster_custom_input = QLineEdit(
            str(DEFAULT_PRINT_PARAMS["xraster_custom_rate_hz"] * 1e-6)
        )
        self.xraster_custom_input.setEnabled(use_custom)
        self.xraster_custom_rate.toggled.connect(
            lambda checked: self.xraster_custom_input.setEnabled(checked)
        )

        xraster_layout.addWidget(self.xraster_default_rate)
        xraster_layout.addWidget(self.xraster_custom_rate)
        xraster_layout.addWidget(self.xraster_custom_input)
        xraster_layout.addWidget(QLabel("MHz"))
        if self.voltage_device is None:
            warning = QLabel("  ⚠️ No voltage device connected; custom rate disabled.")
            xraster_layout.addWidget(warning)
        xraster_layout.addStretch()
        xraster_layout.setContentsMargins(0, 0, 0, 0)

        self.xraster_widget.setLayout(xraster_layout)
        params_layout.addRow("X Raster Sample Rate:", self.xraster_widget)

        params_group.setLayout(params_layout)
        layout.addWidget(params_group)

        self.scan_timing_group = QGroupBox("Calculated Scan Timing")
        self.scan_timing_group.setStyleSheet(GUI_CONFIG["group_box_style"])
        timing_layout = QHBoxLayout()

        def add_timing_readout(label_text: str) -> tuple[QLabel, QLineEdit]:
            readout_layout = QHBoxLayout()
            readout_layout.addStretch()
            label = QLabel(label_text)
            value = QLineEdit()
            readout_layout.addWidget(label)
            value.setDisabled(True)
            readout_layout.addWidget(value)
            readout_layout.addStretch()
            timing_layout.addLayout(readout_layout, 1)
            return label, value

        dwell_time_label, self.actual_dwell_time = add_timing_readout(
            "Actual dwell time:"
        )
        tooltip = (
            "Dwell time is rounded to the nearest whole sample (minimum 1). "
            "With a custom sample rate, actual dwell time may differ from requested."
        )
        dwell_time_label.setToolTip(tooltip)
        self.actual_dwell_time.setToolTip(tooltip)
        _, self.time_per_line = add_timing_readout("Time per line:")
        _, self.scan_speed = add_timing_readout("Scan speed:")

        self.scan_timing_error_label = QLabel()
        self.scan_timing_error_label.setWordWrap(True)
        self.scan_timing_error_label.hide()
        timing_group_layout = QVBoxLayout()
        timing_group_layout.addLayout(timing_layout)
        timing_group_layout.addWidget(self.scan_timing_error_label)
        self.scan_timing_group.setLayout(timing_group_layout)
        layout.addWidget(self.scan_timing_group)

        # Connect saved state and scan timing for print file and parameter inputs
        for print_input in (
            self.matrix_x_input,
            self.matrix_y_input,
            self.matrix_z_input,
            self.dense_matrix_value_input,
            self.npy_path_input,
            self.z_step_input,
            self.time_per_pixel_input,
            self.fov_x_input,
            self.fov_y_input,
            self.xraster_custom_input,
        ):
            print_input.textChanged.connect(self.saveState)
            print_input.textChanged.connect(self.updateScanTiming)
        self.xraster_custom_rate.toggled.connect(self.saveState)
        self.xraster_custom_rate.toggled.connect(self.updateScanTiming)

        # Only save state for matrix type; timing is updated by onMatrixTypeChanged
        matrix_type_group.buttonClicked.connect(self.saveState)

        # Initialize enabled state based on radio button default (after all widgets are created)
        self.onMatrixTypeChanged()

        calibration_group = QGroupBox("Calibration")
        calibration_group.setStyleSheet(GUI_CONFIG["group_box_style"])
        calibration_layout = QFormLayout()
        calibration_layout.setLabelAlignment(
            Qt.Alignment(Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
        )

        aom_lut_layout = QHBoxLayout()
        self.aom_lut_path_input = QLineEdit()
        self.aom_lut_path_input.textChanged.connect(self.saveState)
        self.load_aom_lut_button = QPushButton("Load AOM LUT")
        self.load_aom_lut_button.clicked.connect(self.loadAOMLUTFile)
        aom_lut_layout.addWidget(self.aom_lut_path_input)
        aom_lut_layout.addWidget(self.load_aom_lut_button)
        aom_lut_label = QLabel("AOM LUT:")
        calibration_layout.addRow(aom_lut_label, aom_lut_layout)

        ff_layout = QHBoxLayout()
        self.ff_calibration_checkbox = QCheckBox("Flat-Field Calibration:")
        self.ff_calibration_path_input = QLineEdit()
        self.ff_calibration_path_input.setEnabled(False)
        self.ff_calibration_path_input.textChanged.connect(self.saveState)
        self.load_ff_calibration_button = QPushButton("Load Flat-field")
        self.load_ff_calibration_button.setEnabled(False)
        self.load_ff_calibration_button.clicked.connect(self.loadFFCalibrationFile)
        self.ff_calibration_checkbox.toggled.connect(
            self.ff_calibration_path_input.setEnabled
        )
        self.ff_calibration_checkbox.toggled.connect(
            self.load_ff_calibration_button.setEnabled
        )
        self.ff_calibration_checkbox.toggled.connect(self.saveState)
        ff_layout.addWidget(self.ff_calibration_path_input)
        ff_layout.addWidget(self.load_ff_calibration_button)
        calibration_layout.addRow(self.ff_calibration_checkbox, ff_layout)

        self.ff_fov_x_input = QLineEdit()
        self.ff_fov_y_input = QLineEdit()
        ff_fov_layout = QHBoxLayout()
        for axis, field in (("X", self.ff_fov_x_input), ("Y", self.ff_fov_y_input)):
            field.setEnabled(False)
            field.setToolTip(f"Measured flat-field calibration FOV {axis} (µm)")
            field.textChanged.connect(self.saveState)
            self.ff_calibration_checkbox.toggled.connect(field.setEnabled)
            label = QLabel(f"Flat-field FOV {axis} (µm):")
            ff_fov_layout.addWidget(label)
            ff_fov_layout.addWidget(field)
        calibration_layout.addRow("", ff_fov_layout)

        calibration_group.setLayout(calibration_layout)
        layout.addWidget(calibration_group)
        self.ff_calibration_checkbox.setFont(aom_lut_label.font())
        calibration_layout.setAlignment(
            self.ff_calibration_checkbox, Qt.AlignmentFlag.AlignVCenter
        )
        button_size = self.load_aom_lut_button.sizeHint().expandedTo(
            self.load_ff_calibration_button.sizeHint()
        )
        self.load_aom_lut_button.setFixedSize(button_size)
        self.load_ff_calibration_button.setFixedSize(button_size)

        self.pointscan_button = QPushButton("Start Print")
        self.pointscan_button.clicked.connect(self.runPointscan)
        layout.addWidget(self.pointscan_button)

        position_group = QGroupBox("Position Control")
        position_group.setStyleSheet(GUI_CONFIG["group_box_style"])
        position_layout = QVBoxLayout()

        def add_labeled_column(h_layout, label_text, widget, align_widget=False):
            col = QVBoxLayout()
            label = QLabel(label_text)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(label)
            if align_widget:
                widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(widget)
            h_layout.addLayout(col)

        def add_button_column(h_layout, button_text, callback):
            col = QVBoxLayout()
            col.addWidget(QLabel(""))
            btn = QPushButton(button_text)
            btn.clicked.connect(callback)
            col.addWidget(btn)
            h_layout.addLayout(col)
            return btn

        def set_equal_stretch(h_layout, count=4):
            for i in range(count):
                h_layout.setStretch(i, 1)

        # Current position row
        current_pos_layout = QHBoxLayout()
        self.x_pos_label = QLabel("0.000")
        self.y_pos_label = QLabel("0.000")
        self.z_pos_label = QLabel("0.000")
        for label_text, widget in [
            ("Current X (µm):", self.x_pos_label),
            ("Current Y (µm):", self.y_pos_label),
            ("Current Z (µm):", self.z_pos_label),
        ]:
            add_labeled_column(
                current_pos_layout, label_text, widget, align_widget=True
            )
        # Store label references for controller name updates
        self.x_label = current_pos_layout.itemAt(0).layout().itemAt(0).widget()
        self.y_label = current_pos_layout.itemAt(1).layout().itemAt(0).widget()
        self.z_label = current_pos_layout.itemAt(2).layout().itemAt(0).widget()
        self.set_home_button = add_button_column(
            current_pos_layout, "Set as Home", self.setHome
        )
        set_equal_stretch(current_pos_layout)
        position_layout.addLayout(current_pos_layout)

        # Move to row
        move_layout = QHBoxLayout()
        self.x_input = QLineEdit("0")
        self.y_input = QLineEdit("0")
        self.z_input = QLineEdit("0")
        for label_text, widget in [
            ("X (µm):", self.x_input),
            ("Y (µm):", self.y_input),
            ("Z (µm):", self.z_input),
        ]:
            add_labeled_column(move_layout, label_text, widget)
        self.move_to_button = add_button_column(
            move_layout, "Move To", self.moveToPosition
        )
        set_equal_stretch(move_layout)
        position_layout.addLayout(move_layout)

        # Move by row
        move_by_layout = QHBoxLayout()
        self.x_by_input = QLineEdit("0")
        self.y_by_input = QLineEdit("0")
        self.z_by_input = QLineEdit("0")
        for label_text, widget in [
            ("ΔX (µm):", self.x_by_input),
            ("ΔY (µm):", self.y_by_input),
            ("ΔZ (µm):", self.z_by_input),
        ]:
            add_labeled_column(move_by_layout, label_text, widget)
        self.move_by_button = add_button_column(
            move_by_layout, "Move By", self.moveByPosition
        )
        set_equal_stretch(move_by_layout)
        position_layout.addLayout(move_by_layout)

        # Home position row
        home_layout = QHBoxLayout()
        self.home_x_label = QLabel("0.000")
        self.home_y_label = QLabel("0.000")
        self.home_z_label = QLabel("0.000")
        for label_text, widget in [
            ("Home X (µm):", self.home_x_label),
            ("Home Y (µm):", self.home_y_label),
            ("Home Z (µm):", self.home_z_label),
        ]:
            add_labeled_column(home_layout, label_text, widget, align_widget=True)
        self.move_home_button = add_button_column(home_layout, "Go Home", self.moveHome)
        set_equal_stretch(home_layout)
        position_layout.addLayout(home_layout)

        # Sample swap row
        swap_layout = QHBoxLayout()
        self.swap_sample_button = QPushButton("Swap Sample")
        self.swap_sample_button.clicked.connect(self.swapSample)
        self.swap_complete_button = QPushButton("Swap Complete")
        self.swap_complete_button.clicked.connect(self.swapComplete)
        self.swap_complete_button.setEnabled(False)
        swap_layout.addWidget(self.swap_sample_button)
        swap_layout.addWidget(self.swap_complete_button)
        position_layout.addLayout(swap_layout)

        position_group.setLayout(position_layout)
        layout.addWidget(position_group)

        minimap_layout = QHBoxLayout()

        # Simple XY plot with Z colorbar
        self.minimap_figure, self.minimap_ax = plt.subplots()
        self.minimap_figure.patch.set_facecolor("none")
        self.minimap_ax.set_facecolor("none")
        self.minimap_canvas = FigureCanvas(self.minimap_figure)
        self.minimap_canvas.setFixedSize(*GUI_CONFIG["minimap_size"])

        # Limits are defined in the GUI axis frame, so no swap is needed here.
        x_limits = STAGE_POSITION_LIMITS["axis_limits"]["X"]
        y_limits = STAGE_POSITION_LIMITS["axis_limits"]["Y"]
        z_limits = STAGE_POSITION_LIMITS["axis_limits"]["Z"]
        self.z_min_nm = z_limits["min"]
        self.z_max_nm = z_limits["max"]

        self.minimap_ax.set_xlim(x_limits["min"] / 1e3, x_limits["max"] / 1e3)
        self.minimap_ax.set_ylim(y_limits["min"] / 1e3, y_limits["max"] / 1e3)
        self.minimap_ax.set_aspect("equal", adjustable="box")

        # ~6 major ticks for the current limits, with 5 subdivisions each.
        for axis in [self.minimap_ax.xaxis, self.minimap_ax.yaxis]:
            axis.set_major_locator(MaxNLocator(nbins=6))
            axis.set_minor_locator(AutoMinorLocator(5))

        self.minimap_ax.grid(True, which="minor", linewidth=1, alpha=0.3, linestyle=":")
        self.minimap_ax.grid(True, which="major", linewidth=1, alpha=0.5)
        self.minimap_ax.axhline(y=0, color="black", linewidth=1.5, zorder=1)
        self.minimap_ax.axvline(x=0, color="black", linewidth=1.5, zorder=1)
        self.minimap_ax.set_xlabel("X (µm)", fontsize=12)
        self.minimap_ax.set_ylabel("Y (µm)", fontsize=12)
        (self.position_point,) = self.minimap_ax.plot(
            0, 0, "r+", markersize=20, markeredgewidth=2, zorder=10
        )

        # Z colorbar: create colormap function (using microns)
        self.z_min_um = self.z_min_nm / 1e3
        self.z_max_um = self.z_max_nm / 1e3

        def create_z_colormap(z_pos_um):
            z_norm = (z_pos_um - self.z_min_um) / (self.z_max_um - self.z_min_um)
            red_width = 0.01
            red_start = max(0, z_norm - red_width)
            red_end = min(1, z_norm + red_width)
            light_gray = (0.85, 0.85, 0.85)
            red_color = (1.0, 0.2, 0.2)

            positions = [0]
            colors = [light_gray]
            if red_start > 0:
                positions.append(red_start)
                colors.append(light_gray)
            positions.extend([red_start, red_end])
            colors.extend([red_color, red_color])
            if red_end < 1:
                positions.extend([red_end, 1])
                colors.extend([light_gray, light_gray])
            return LinearSegmentedColormap.from_list(
                "z_cmap", list(zip(positions, colors))
            )

        self.create_z_colormap = create_z_colormap
        self.z_cmap = create_z_colormap(self.z_min_um)
        self.z_mappable = ScalarMappable(
            cmap=self.z_cmap, norm=Normalize(self.z_min_um, self.z_max_um)
        )
        self.z_mappable.set_array([])
        self.z_cbar = self.minimap_figure.colorbar(
            self.z_mappable, ax=self.minimap_ax, orientation="vertical"
        )
        self.z_cbar.ax.set_title("Z (µm)", fontsize=12)
        self.z_cbar.ax.set_facecolor("none")
        self.minimap_canvas.draw()

        minimap_layout.addWidget(self.minimap_canvas)

        minimap_layout.setSpacing(10)

        layout.addLayout(minimap_layout)

        self.laser_button = QPushButton("Laser: OFF")
        self.laser_button.clicked.connect(self.toggleLaser)
        layout.addWidget(self.laser_button)

    def initJoystickThread(self) -> None:
        self.joystick_thread = JoystickThread(self.controllers, self.movement_lock)
        self.joystick_thread.toggle_laser.connect(self.toggleLaser)
        self.joystick_thread.run_pointscan.connect(self.runPointscan)
        self.joystick_thread.position_update.connect(self.updatePosition)
        self.joystick_thread.start()

    def updatePosition(self) -> None:
        x_pos = self.x_controller.position
        y_pos = self.y_controller.position
        z_pos = self.z_controller.position

        if hasattr(self, "x_label"):
            self.x_label.setText(f"{self.x_controller.__class__.__name__}\nCurrent X (µm):")  # type: ignore
            self.y_label.setText(f"{self.y_controller.__class__.__name__}\nCurrent Y (µm):")  # type: ignore
            self.z_label.setText(f"{self.z_controller.__class__.__name__}\nCurrent Z (µm):")  # type: ignore

        if x_pos is not None and z_pos is not None and y_pos is not None:
            self.x_pos_label.setText(f"{x_pos/1e3:9.3f}")
            self.y_pos_label.setText(f"{y_pos/1e3:9.3f}")
            self.z_pos_label.setText(f"{z_pos/1e3:9.3f}")
            self.home_x_label.setText(f"{self.home_x/1e3:9.3f}")
            self.home_y_label.setText(f"{self.home_y/1e3:9.3f}")
            self.home_z_label.setText(f"{self.home_z/1e3:9.3f}")

            x_um = x_pos / 1e3
            y_um = y_pos / 1e3
            z_um = z_pos / 1e3

            # Update matplotlib plot
            self.position_point.set_data([x_um], [y_um])
            self.z_cmap = self.create_z_colormap(z_um)
            self.z_mappable.set_cmap(self.z_cmap)
            self.z_cbar.update_normal(self.z_mappable)

            self.minimap_canvas.draw_idle()

    def onMatrixTypeChanged(self) -> None:
        use_dense = self.dense_radio.isChecked()
        self.npy_path_input.setEnabled(not use_dense)
        self.load_npy_button.setEnabled(not use_dense)
        self.matrix_x_input.setEnabled(use_dense)
        self.matrix_y_input.setEnabled(use_dense)
        self.matrix_z_input.setEnabled(use_dense)
        self.dense_matrix_value_input.setEnabled(use_dense)
        self.updateScanTiming()

    def _printItemFromGuiInputs(self) -> PrintItem:
        """Create a print item for a single print (dense or NPY)"""
        z_step = float(self.z_step_input.text())
        time_per_pixel = float(self.time_per_pixel_input.text())
        fov_x = float(self.fov_x_input.text())
        fov_y = float(self.fov_y_input.text())
        matrix_x = int(self.matrix_x_input.text())
        matrix_y = int(self.matrix_y_input.text())
        matrix_z = int(self.matrix_z_input.text())
        use_custom_xraster_rate = self.xraster_custom_rate.isChecked()
        xraster_custom_rate_hz = float(self.xraster_custom_input.text()) * 1e6

        use_dense = self.dense_radio.isChecked()
        dense_value = float(self.dense_matrix_value_input.text()) if use_dense else 0.0
        npy_path = self.npy_path_input.text() if not use_dense else ""

        return PrintItem.from_gui_inputs(
            use_dense=use_dense,
            npy_path=npy_path,
            matrix_x=matrix_x,
            matrix_y=matrix_y,
            matrix_z=matrix_z,
            dense_value=dense_value,
            z_step=z_step,
            time_per_pixel=time_per_pixel,
            fov_x=fov_x,
            fov_y=fov_y,
            use_custom_xraster_rate=use_custom_xraster_rate,
            xraster_custom_rate_hz=xraster_custom_rate_hz,
        )

    def updateScanTiming(self) -> None:
        """Preview active scan timing without loading or generating a volume."""

        def _clear_calculations():
            self.actual_dwell_time.clear()
            self.time_per_line.clear()
            self.scan_speed.clear()

        _clear_calculations()
        self.scan_timing_error_label.clear()
        self.scan_timing_error_label.hide()

        try:
            print_item = self._printItemFromGuiInputs()
            print_item.validate_print_params()
            scan_params = ScanParams.from_print_item(print_item, self.voltage_device)
            self.actual_dwell_time.setText(f"{scan_params.actual_dwell_time_us:.3f} µs")
            self.time_per_line.setText(f"{scan_params.active_line_time_ms:.3f} ms")
            self.scan_speed.setText(f"{scan_params.scan_speed_mm_s:.3f} mm/s")
        except Exception as error:
            _clear_calculations()
            self.scan_timing_error_label.setText(f"Timing unavailable: {error}")
            self.scan_timing_error_label.show()

    def _loadFile(self, path_input: QLineEdit, title: str, file_filter: str) -> None:
        """Generic file loading dialog."""
        initial_dir = os.path.dirname(path_input.text()) if path_input.text() else ""
        # Use Qt's dialog to avoid native Windows dialog freezing after MotionSynergy initialization
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            title,
            initial_dir,
            file_filter,
            options=QFileDialog.DontUseNativeDialog,
        )
        if file_path:
            path_input.setText(file_path)

    def loadNPYFile(self) -> None:
        """Load NumPy file (NPY or NPZ)."""
        self._loadFile(
            self.npy_path_input, "Select NumPy file", "NumPy Files (*.npy *.npz)"
        )

    def loadAOMLUTFile(self) -> None:
        """Select an AOM calibration LUT file."""
        self._loadFile(
            self.aom_lut_path_input, "Select AOM LUT File", "CSV Files (*.csv)"
        )

    def loadFFCalibrationFile(self) -> None:
        """Select a flat-field calibration matrix."""
        self._loadFile(
            self.ff_calibration_path_input,
            "Select Flat-Field Calibration File",
            "NumPy Files (*.npy *.npz)",
        )

    def runPointscan(self) -> None:
        if not self.is_printing:
            if self.movement_lock.tryLock():
                try:
                    if self.laser_thread and self.laser_thread.isRunning():
                        try:
                            print("Turning off laser before starting print...")
                            self.laser_thread.stop()
                            self.laser_thread.wait(THREADING_CONFIG["wait_timeout_ms"])
                        except Exception as e:
                            print(f"Error turning laser off before printing: {e}")

                    try:
                        print_item = self._printItemFromGuiInputs()
                        self.initial_z_pos = self.z_controller.position

                        # Initialize AOM calibrator
                        aom_lut_path = self.aom_lut_path_input.text()
                        if not os.path.isfile(aom_lut_path):
                            raise ValueError(
                                f"AOM LUT file not found: '{aom_lut_path}'"
                            )
                        try:
                            aom_calibrator = AOMCalibrator(aom_lut_path)
                        except Exception as e:
                            raise Exception(
                                f"Failed to initialize AOM LUT calibration for {aom_lut_path}: {e}"
                            )

                        print(f"AOM calibration initialized with LUT: {aom_lut_path}")
                        if aom_calibrator.warnings:
                            response = QMessageBox.warning(
                                self,
                                "AOM LUT Warnings",
                                "\n\n".join(aom_calibrator.warnings),
                                QMessageBox.Ok | QMessageBox.Cancel,
                                QMessageBox.Cancel,
                            )
                            if response != QMessageBox.Ok:
                                return

                        ff_calibrator = None
                        if self.ff_calibration_checkbox.isChecked():
                            ff_calibration_file = self.ff_calibration_path_input.text()
                            if not os.path.isfile(ff_calibration_file):
                                raise ValueError(
                                    f"Flat-field calibration file not found: '{ff_calibration_file}'"
                                )
                            try:
                                ff_fov_x = float(self.ff_fov_x_input.text())
                                ff_fov_y = float(self.ff_fov_y_input.text())
                            except ValueError:
                                raise ValueError(
                                    "Flat-field FOV X and Y must be numbers (µm)."
                                )
                            try:
                                ff_calibrator = FFCalibrator(
                                    ff_calibration_file, ff_fov_x, ff_fov_y
                                )
                            except Exception as e:
                                raise Exception(
                                    f"Failed to initialize flat-field calibration for {ff_calibration_file}: {e}"
                                )
                            print(
                                f"Flat-field calibration initialized with file: {ff_calibration_file}"
                            )

                        self.pointscan_thread = PointscanThread(
                            z_stage=self.z_controller,
                            voltage_device=self.voltage_device,
                            movement_lock=self.movement_lock,
                            print_item=print_item,
                            aom_calibrator=aom_calibrator,
                            ff_calibrator=ff_calibrator,
                        )

                        self.pointscan_thread.finished.connect(self.onPointscanFinished)
                        self.pointscan_thread.start()

                        self.is_printing = True
                        self.pointscan_button.setText("Stop Print")
                    except ValueError as e:
                        print(f"Invalid parameter value: {e}")
                    except Exception as e:
                        print(f"Error starting print: {e}")
                finally:
                    self.movement_lock.unlock()
            else:
                print(
                    "[GUI] Could not acquire movement lock to start print. Movement may be in progress."
                )
        else:
            # Stop print - can be called without lock since stop() just sets a flag
            if self.pointscan_thread:
                self.pointscan_thread.stop()
            self.is_printing = False
            self.pointscan_button.setText("Start Print")

    def onPointscanFinished(self) -> None:
        if self.movement_lock.tryLock():
            try:
                self.z_controller.move(self.initial_z_pos)
            finally:
                self.movement_lock.unlock()
        else:
            print("[GUI] WARNING: Could not acquire lock for post-print Z movement")

        # Update GUI state after movement completes
        self.is_printing = False
        self.pointscan_button.setText("Start Print")

    def toggleLaser(self) -> None:
        if self.is_printing:
            print("Cannot toggle laser while printing is in progress")
            return

        try:
            if not self.laser_thread or (
                self.laser_thread and not self.laser_thread.isRunning()
            ):
                # Turn laser ON using maximum aom channel amplitude
                self.laser_thread = LaserThread(
                    voltage_device=self.voltage_device,
                    voltage=VOLTAGE_AMPLITUDES["aom"],
                    channel="aom",
                )
                self.laser_thread.finished.connect(self.onLaserFinished)
                self.laser_thread.error.connect(self.onLaserError)
                self.laser_thread.start()
                self.laser_button.setText("Laser: ON")
            else:
                # Turn laser OFF
                if self.laser_thread and self.laser_thread.isRunning():
                    self.laser_thread.stop()

        except Exception as e:
            print(f"Error toggling laser: {e}")

    def onLaserFinished(self) -> None:
        self.laser_button.setText("Laser: OFF")

    def onLaserError(self, error_msg: str) -> None:
        print(f"Error occurred while running laser: {error_msg}")
        self.laser_button.setText("Laser: OFF")

    def saveState(self) -> None:
        state = {
            "z_step": self.z_step_input.text(),
            "time_per_pixel": self.time_per_pixel_input.text(),
            "fov_x": self.fov_x_input.text(),
            "fov_y": self.fov_y_input.text(),
            "use_custom_xraster_rate": self.xraster_custom_rate.isChecked(),
            "xraster_custom_rate_hz": self.xraster_custom_input.text(),
            "matrix_x": self.matrix_x_input.text(),
            "matrix_y": self.matrix_y_input.text(),
            "matrix_z": self.matrix_z_input.text(),
            "dense_matrix_value": self.dense_matrix_value_input.text(),
            "use_dense": self.dense_radio.isChecked(),
            "npy_path": self.npy_path_input.text(),
            "aom_lut_path": self.aom_lut_path_input.text(),
            "ff_calibration_enabled": self.ff_calibration_checkbox.isChecked(),
            "ff_calibration_path": self.ff_calibration_path_input.text(),
            "ff_fov_x": self.ff_fov_x_input.text(),
            "ff_fov_y": self.ff_fov_y_input.text(),
            "x_position": self.x_controller.position,
            "y_position": self.y_controller.position,
            "z_position": self.z_controller.position,
            "home_x": self.home_x,
            "home_y": self.home_y,
            "home_z": self.home_z,
        }
        os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
        with open(self.state_file, "w") as f:
            json.dump(state, f)

    def loadState(self) -> None:
        """Load UI state from file."""
        if not os.path.isfile(self.state_file):
            return

        try:
            with open(self.state_file, "r") as f:
                state = json.load(f)

            self.z_step_input.setText(
                state.get("z_step", str(DEFAULT_PRINT_PARAMS["z_step"]))
            )
            self.time_per_pixel_input.setText(
                state.get("time_per_pixel", str(DEFAULT_PRINT_PARAMS["time_per_pixel"]))
            )
            self.fov_x_input.setText(
                state.get("fov_x", str(DEFAULT_PRINT_PARAMS["fov_x"]))
            )
            self.fov_y_input.setText(
                state.get("fov_y", str(DEFAULT_PRINT_PARAMS["fov_y"]))
            )
            use_custom = (
                state.get(
                    "use_custom_xraster_rate",
                    DEFAULT_PRINT_PARAMS["use_custom_xraster_rate"],
                )
                and self.voltage_device is not None
            )
            self.xraster_default_rate.setChecked(not use_custom)
            self.xraster_custom_rate.setChecked(use_custom)
            self.xraster_custom_input.setText(
                state.get(
                    "xraster_custom_rate_hz",
                    str(DEFAULT_PRINT_PARAMS["xraster_custom_rate_hz"] * 1e-6),
                )
            )
            self.matrix_x_input.setText(
                state.get("matrix_x", str(DEFAULT_PRINT_FILE_PARAMS["matrix_x"]))
            )
            self.matrix_y_input.setText(
                state.get("matrix_y", str(DEFAULT_PRINT_FILE_PARAMS["matrix_y"]))
            )
            self.matrix_z_input.setText(
                state.get("matrix_z", str(DEFAULT_PRINT_FILE_PARAMS["matrix_z"]))
            )
            self.dense_matrix_value_input.setText(
                state.get(
                    "dense_matrix_value",
                    str(DEFAULT_PRINT_FILE_PARAMS["dense_matrix_value"]),
                )
            )
            self.npy_path_input.setText(state.get("npy_path", ""))
            self.aom_lut_path_input.setText(state.get("aom_lut_path", ""))
            self.ff_calibration_path_input.setText(state.get("ff_calibration_path", ""))
            self.ff_fov_x_input.setText(state.get("ff_fov_x", ""))
            self.ff_fov_y_input.setText(state.get("ff_fov_y", ""))
            self.ff_calibration_checkbox.setChecked(
                state.get("ff_calibration_enabled", False)
            )

            use_dense = state.get("use_dense", True)
            if use_dense:
                self.dense_radio.setChecked(True)
            else:
                self.npy_radio.setChecked(True)
            self.onMatrixTypeChanged()
            reference_pos = XERYON_CONFIG["reference_position"]
            self.home_x = state.get("home_x", reference_pos[self.axis_map["X"]])
            self.home_y = state.get("home_y", reference_pos[self.axis_map["Y"]])
            self.home_z = state.get("home_z", reference_pos[self.axis_map["Z"]])
        except Exception as e:
            print(f"Error loading state: {e}")

    def closeEvent(self, event) -> None:
        self.saveState()
        self.update_timer.stop()
        self.position_save_timer.stop()

        if self.pointscan_thread and self.pointscan_thread.isRunning():
            self.pointscan_thread.stop()
            self.pointscan_thread.wait()

        if self.laser_thread and self.laser_thread.isRunning():
            self.laser_thread.stop()
            self.laser_thread.wait()

        if self.joystick_thread and self.joystick_thread.isRunning():
            self.joystick_thread.stop()

        for controller in self.controllers:
            controller.close()

        if isinstance(self.z_controller, DoverController):
            shutdown_motion_synergy_api()

        event.accept()

    def moveToPosition(self) -> None:
        if self.movement_lock.tryLock():
            try:
                try:
                    x_target = int(float(self.x_input.text()) * 1e3)
                    y_target = int(float(self.y_input.text()) * 1e3)
                    z_target = int(float(self.z_input.text()) * 1e3)
                except ValueError:
                    print("Invalid position values. Please enter numeric values.")
                    return

                self.x_controller.move(x_target)
                self.y_controller.move(y_target)
                self.z_controller.move(z_target)
            finally:
                self.movement_lock.unlock()

    def moveByPosition(self) -> None:
        if self.movement_lock.tryLock():
            try:
                try:
                    x_delta = int(float(self.x_by_input.text()) * 1e3)
                    y_delta = int(float(self.y_by_input.text()) * 1e3)
                    z_delta = int(float(self.z_by_input.text()) * 1e3)
                except ValueError:
                    print("Invalid position values. Please enter numeric values.")
                    return

                self.x_controller.move(
                    self.x_controller.get_desired_position() + x_delta
                )
                self.y_controller.move(
                    self.y_controller.get_desired_position() + y_delta
                )
                self.z_controller.move(
                    self.z_controller.get_desired_position() + z_delta
                )

                self.x_by_input.setText("0")
                self.y_by_input.setText("0")
                self.z_by_input.setText("0")
            finally:
                self.movement_lock.unlock()

    def setHome(self) -> None:
        if self.x_controller.position is not None:
            self.home_x = self.x_controller.position
        if self.y_controller.position is not None:
            self.home_y = self.y_controller.position
        if self.z_controller.position is not None:
            self.home_z = self.z_controller.position
        self.saveState()

    def moveHome(self) -> None:
        if self.movement_lock.tryLock():
            try:
                self.x_controller.move(self.home_x)
                self.y_controller.move(self.home_y)
                self.z_controller.move(self.home_z)
            finally:
                self.movement_lock.unlock()

    def _confirmFixtureDown(self) -> bool:
        msg = QMessageBox(self)
        msg.setWindowTitle("Swap Warning")
        msg.setText("Has the mechanical fixture been moved all the way down?")
        msg.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        msg.setDefaultButton(QMessageBox.No)
        return msg.exec_() == QMessageBox.Yes

    def swapSample(self) -> None:
        if self.is_printing or not self._confirmFixtureDown():
            return

        if not self.movement_lock.tryLock():
            print("[GUI] Could not acquire movement lock for sample swap.")
            return
        try:
            return_position = {
                "x": self.x_controller.get_desired_position(),
                "y": self.y_controller.get_desired_position(),
                "z": self.z_controller.get_desired_position(),
            }
            if any(pos is None for pos in return_position.values()):
                print("[GUI] Could not read stage position, aborting sample swap.")
                return
            self.swap_return_position = return_position

            if isinstance(self.z_controller, DoverController):
                self.z_controller.move(
                    SWAP_SAMPLE_POSITION["z"],
                    wait_for_settled=True,
                    ignore_limits=True,  # type: ignore[call-arg]
                )
            self.y_controller.move(SWAP_SAMPLE_POSITION["y"], ignore_limits=True)  # type: ignore[call-arg]
            self.x_controller.move(SWAP_SAMPLE_POSITION["x"], ignore_limits=True)  # type: ignore[call-arg]
        finally:
            self.movement_lock.unlock()

        self.swap_sample_button.setEnabled(False)
        self.swap_complete_button.setEnabled(True)

    def swapComplete(self) -> None:
        if (
            self.is_printing
            or self.swap_return_position is None
            or not self._confirmFixtureDown()
        ):
            return

        if not self.movement_lock.tryLock():
            print("[GUI] Could not acquire movement lock for sample swap.")
            return
        try:
            self.x_controller.move(
                self.swap_return_position["x"], wait_for_settled=True
            )
            self.y_controller.move(
                self.swap_return_position["y"], wait_for_settled=True
            )
            if isinstance(self.z_controller, DoverController):
                self.z_controller.move(self.swap_return_position["z"])
        finally:
            self.movement_lock.unlock()

        self.swap_return_position = None
        self.swap_complete_button.setEnabled(False)
        self.swap_sample_button.setEnabled(True)
