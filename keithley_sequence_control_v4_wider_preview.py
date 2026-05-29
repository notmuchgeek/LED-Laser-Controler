"""
Keithley Current Source Sequence Control, v4 manual and recurrent realtime voltage

This version keeps both recurrent and manual sequence control.
It removes the user editable COM port, the user editable max current field,
the measured current display, and the voltage sample/read interval field.

Key behaviour
-------------
1. COM port is fixed by DEFAULT_COM_PORT.
2. Voltage compliance is editable in the GUI.
3. Internal current safety limit is fixed by INTERNAL_MAX_CURRENT_MA.
4. Manual mode is selected by default.
5. Preview updates automatically when inputs change.
6. Save CSV (Source) writes an Origin-friendly source-current waveform CSV.
7. During every ON step, voltage is read and displayed repeatedly as fast as
   the Keithley and serial link respond.
8. STOP interrupts the sequence and sends :OUTP OFF.

Please verify DEFAULT_COM_PORT, DEFAULT_BAUDRATE, voltage compliance, and the
Keithley model before connecting a real device.
"""

import csv
import json
import os
import threading
import time
from datetime import datetime

import wx
import serial

import matplotlib
matplotlib.use("WXAgg")
from matplotlib.backends.backend_wxagg import FigureCanvasWxAgg
from matplotlib.figure import Figure


DEFAULT_COM_PORT = "COM11"
DEFAULT_BAUDRATE = 19200
DEFAULT_COMPLIANCE_V = 5.0
INTERNAL_MAX_CURRENT_MA = 110.0
SERIAL_TIMEOUT_S = 1.0


class KeithleySequenceFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title="Keithley Current Source Sequence Control", size=(1600, 900))

        self.running = False
        self.stop_event = threading.Event()
        self.worker_thread = None
        self.serial_lock = threading.Lock()
        self.active_serial = None
        self.data_rows = []

        self.manual_off_checks = {}
        self.manual_off_times = {}
        self.manual_on_checks = {}
        self.manual_on_currents = {}
        self.manual_on_times = {}

        self.initialising = True
        self.build_ui()
        self.cb_manual.SetValue(True)
        self.initialising = False

        self.Centre()
        self.update_mode_controls()
        self.update_preview()

    # ------------------------------------------------------------------
    # GUI construction
    # ------------------------------------------------------------------
    def build_ui(self):
        root = wx.Panel(self)
        main_sizer = wx.BoxSizer(wx.HORIZONTAL)

        left_panel = self.build_left_control_panel(root)
        right_panel = self.build_right_preview_panel(root)

        main_sizer.Add(left_panel, 0, wx.EXPAND | wx.ALL, 8)
        main_sizer.Add(right_panel, 1, wx.EXPAND | wx.TOP | wx.RIGHT | wx.BOTTOM, 8)

        root.SetSizer(main_sizer)
        self.SetMinSize((1200, 720))

    def build_left_control_panel(self, parent):
        scrolled = wx.ScrolledWindow(parent, style=wx.VSCROLL | wx.HSCROLL)
        scrolled.SetScrollRate(10, 20)
        scrolled.SetMinSize((575, -1))

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.build_global_settings(scrolled), 0, wx.EXPAND | wx.ALL, 6)
        sizer.Add(self.build_mode_selection(scrolled), 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        self.notebook = self.build_mode_notebook(scrolled)
        sizer.Add(self.notebook, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        scrolled.SetSizer(sizer)
        return scrolled

    def build_right_preview_panel(self, parent):
        panel = wx.Panel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.build_preview(panel), 4, wx.EXPAND | wx.BOTTOM, 8)
        sizer.Add(self.build_log(panel), 1, wx.EXPAND)
        panel.SetSizer(sizer)
        return panel

    def build_global_settings(self, parent):
        box = wx.StaticBoxSizer(wx.VERTICAL, parent, "Global settings")
        grid = wx.FlexGridSizer(rows=4, cols=3, vgap=7, hgap=6)
        grid.AddGrowableCol(1, 1)

        self.com_port_label = wx.StaticText(parent, label=f"{DEFAULT_COM_PORT}  fixed in code")
        self.tc_compliance = wx.TextCtrl(parent, value=str(DEFAULT_COMPLIANCE_V))
        self.tc_measured_voltage = wx.TextCtrl(parent, style=wx.TE_READONLY)
        self.tc_step_status = wx.TextCtrl(parent, style=wx.TE_READONLY)

        self.add_labeled_row(grid, parent, "COM port", self.com_port_label, "")
        self.add_labeled_row(grid, parent, "Voltage compliance", self.tc_compliance, "V")
        self.add_labeled_row(grid, parent, "Measured voltage", self.tc_measured_voltage, "V")
        self.add_labeled_row(grid, parent, "Step status", self.tc_step_status, "")

        self.btn_save_source = wx.Button(parent, label="Save CSV (Source)")
        self.btn_save_params = wx.Button(parent, label="Save Parameters")
        self.btn_load_params = wx.Button(parent, label="Load Parameters")
        self.btn_start = wx.Button(parent, label="START")
        self.btn_stop = wx.Button(parent, label="STOP")
        self.btn_start.SetBackgroundColour(wx.Colour(0, 210, 0))
        self.btn_stop.SetBackgroundColour(wx.Colour(240, 70, 70))

        # Keep all five buttons on one row without forcing the left panel too wide.
        for btn in [
            self.btn_save_source,
            self.btn_save_params,
            self.btn_load_params,
            self.btn_start,
            self.btn_stop,
        ]:
            btn.SetMinSize((96, 28))

        self.btn_save_source.Bind(wx.EVT_BUTTON, self.on_save_source_csv)
        self.btn_save_params.Bind(wx.EVT_BUTTON, self.on_save_parameters)
        self.btn_load_params.Bind(wx.EVT_BUTTON, self.on_load_parameters)
        self.btn_start.Bind(wx.EVT_BUTTON, self.on_start)
        self.btn_stop.Bind(wx.EVT_BUTTON, self.on_stop)

        button_row = wx.BoxSizer(wx.HORIZONTAL)
        for btn in [
            self.btn_save_source,
            self.btn_save_params,
            self.btn_load_params,
            self.btn_start,
            self.btn_stop,
        ]:
            button_row.Add(btn, 1, wx.EXPAND | wx.RIGHT, 5)

        box.Add(grid, 0, wx.EXPAND | wx.ALL, 8)
        box.Add(button_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self.tc_compliance.Bind(wx.EVT_TEXT, self.on_any_input_change)
        return box

    def build_mode_selection(self, parent):
        box = wx.StaticBoxSizer(wx.VERTICAL, parent, "Mode selection")

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.cb_recurrent = wx.CheckBox(parent, label="Recurrent mode")
        self.cb_manual = wx.CheckBox(parent, label="Manual mode")
        self.cb_recurrent.Bind(wx.EVT_CHECKBOX, self.on_mode_checkbox)
        self.cb_manual.Bind(wx.EVT_CHECKBOX, self.on_mode_checkbox)

        row.Add(self.cb_recurrent, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 6)
        row.Add(self.cb_manual, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 6)

        box.Add(row, 0, wx.EXPAND)
        return box

    def build_mode_notebook(self, parent):
        notebook = wx.Notebook(parent)
        notebook.SetMinSize((535, 470))

        self.recurrent_panel = self.build_recurrent_panel(notebook)
        self.manual_panel = self.build_manual_panel(notebook)

        notebook.AddPage(self.recurrent_panel, "Recurrent mode")
        notebook.AddPage(self.manual_panel, "Manual mode")
        return notebook

    def build_recurrent_panel(self, parent):
        panel = wx.Panel(parent)
        box = wx.StaticBoxSizer(wx.VERTICAL, panel, "Recurrent sequence")

        grid = wx.FlexGridSizer(rows=5, cols=3, vgap=8, hgap=6)
        grid.AddGrowableCol(1, 1)

        self.tc_initial_off_time = wx.TextCtrl(panel, value="5")
        self.tc_recurrent_on_current = wx.TextCtrl(panel, value="1")
        self.tc_recurrent_on_time = wx.TextCtrl(panel, value="1")
        self.tc_recurrent_off_time = wx.TextCtrl(panel, value="5")
        self.tc_recurrent_times = wx.TextCtrl(panel, value="3")

        self.add_labeled_row(grid, panel, "Initial OFF time", self.tc_initial_off_time, "s")
        self.add_labeled_row(grid, panel, "Recurrent ON current", self.tc_recurrent_on_current, "mA")
        self.add_labeled_row(grid, panel, "Recurrent ON time", self.tc_recurrent_on_time, "s")
        self.add_labeled_row(grid, panel, "Recurrent OFF time", self.tc_recurrent_off_time, "s")
        self.add_labeled_row(grid, panel, "Recurrent times", self.tc_recurrent_times, "")

        box.Add(grid, 0, wx.EXPAND | wx.ALL, 10)
        panel.SetSizer(box)

        for ctrl in [
            self.tc_initial_off_time,
            self.tc_recurrent_on_current,
            self.tc_recurrent_on_time,
            self.tc_recurrent_off_time,
            self.tc_recurrent_times,
        ]:
            ctrl.Bind(wx.EVT_TEXT, self.on_any_input_change)

        return panel

    def build_manual_panel(self, parent):
        scrolled = wx.ScrolledWindow(parent, style=wx.VSCROLL)
        scrolled.SetScrollRate(0, 20)

        box = wx.StaticBoxSizer(wx.VERTICAL, scrolled, "Manual sequence")
        grid = wx.FlexGridSizer(rows=14, cols=4, vgap=5, hgap=6)
        grid.AddGrowableCol(2, 1)
        grid.AddGrowableCol(3, 1)

        headers = ["Use?", "Event", "Current / mA", "Time / s"]
        for header in headers:
            text = wx.StaticText(scrolled, label=header)
            font = text.GetFont()
            font.SetWeight(wx.FONTWEIGHT_BOLD)
            text.SetFont(font)
            grid.Add(text, 0, wx.ALIGN_CENTER_VERTICAL | wx.BOTTOM, 4)

        for n in range(1, 7):
            off_check = wx.CheckBox(scrolled)
            off_time = wx.TextCtrl(scrolled, value="", size=(150, -1))
            self.manual_off_checks[n] = off_check
            self.manual_off_times[n] = off_time

            grid.Add(off_check, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(wx.StaticText(scrolled, label=f"{self.ordinal(n)} OFF"), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(wx.StaticText(scrolled, label="OFF"), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(off_time, 0, wx.EXPAND)

            on_check = wx.CheckBox(scrolled)
            on_current = wx.TextCtrl(scrolled, value="", size=(145, -1))
            on_time = wx.TextCtrl(scrolled, value="", size=(150, -1))
            self.manual_on_checks[n] = on_check
            self.manual_on_currents[n] = on_current
            self.manual_on_times[n] = on_time

            grid.Add(on_check, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(wx.StaticText(scrolled, label=f"{self.ordinal(n)} ON"), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(on_current, 0, wx.EXPAND)
            grid.Add(on_time, 0, wx.EXPAND)

            off_check.Bind(wx.EVT_CHECKBOX, self.on_manual_row_change)
            on_check.Bind(wx.EVT_CHECKBOX, self.on_manual_row_change)
            off_time.Bind(wx.EVT_TEXT, self.on_any_input_change)
            on_current.Bind(wx.EVT_TEXT, self.on_any_input_change)
            on_time.Bind(wx.EVT_TEXT, self.on_any_input_change)

        off7_check = wx.CheckBox(scrolled)
        off7_time = wx.TextCtrl(scrolled, value="")
        self.manual_off_checks[7] = off7_check
        self.manual_off_times[7] = off7_time

        grid.Add(off7_check, 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(wx.StaticText(scrolled, label="7th OFF"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(wx.StaticText(scrolled, label="OFF"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(off7_time, 0, wx.EXPAND)

        off7_check.Bind(wx.EVT_CHECKBOX, self.on_manual_row_change)
        off7_time.Bind(wx.EVT_TEXT, self.on_any_input_change)

        box.Add(grid, 0, wx.EXPAND | wx.ALL, 10)
        scrolled.SetSizer(box)
        return scrolled

    def build_preview(self, parent):
        box = wx.StaticBoxSizer(wx.VERTICAL, parent, "Preview: source current vs time")
        self.figure = Figure(figsize=(10.5, 5.2))
        self.ax = self.figure.add_subplot(111)
        self.canvas = FigureCanvasWxAgg(parent, -1, self.figure)
        self.canvas.SetMinSize((-1, 500))
        box.Add(self.canvas, 1, wx.EXPAND | wx.ALL, 8)
        return box

    def build_log(self, parent):
        box = wx.StaticBoxSizer(wx.VERTICAL, parent, "Status / log")
        self.log_box = wx.TextCtrl(parent, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.log_box.SetMinSize((-1, 160))
        box.Add(self.log_box, 1, wx.EXPAND | wx.ALL, 8)
        return box

    @staticmethod
    def add_labeled_row(grid, parent, label, ctrl, unit):
        grid.Add(wx.StaticText(parent, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(ctrl, 0, wx.EXPAND | wx.ALIGN_CENTER_VERTICAL)
        grid.Add(wx.StaticText(parent, label=unit), 0, wx.ALIGN_CENTER_VERTICAL)

    @staticmethod
    def ordinal(n):
        if n == 1:
            return "1st"
        if n == 2:
            return "2nd"
        if n == 3:
            return "3rd"
        return f"{n}th"

    # ------------------------------------------------------------------
    # Mode and GUI state
    # ------------------------------------------------------------------
    def on_mode_checkbox(self, event):
        self.update_mode_controls()
        self.update_preview()

    def update_mode_controls(self):
        recurrent_selected = self.cb_recurrent.IsChecked()
        manual_selected = self.cb_manual.IsChecked()

        if recurrent_selected:
            self.cb_manual.SetValue(False)
            self.cb_manual.Disable()
            self.cb_recurrent.Enable()
            self.notebook.SetSelection(0)
            self.set_panel_enabled(self.recurrent_panel, True)
            self.set_panel_enabled(self.manual_panel, False)
        elif manual_selected:
            self.cb_recurrent.SetValue(False)
            self.cb_recurrent.Disable()
            self.cb_manual.Enable()
            self.notebook.SetSelection(1)
            self.set_panel_enabled(self.recurrent_panel, False)
            self.set_panel_enabled(self.manual_panel, True)
        else:
            self.cb_recurrent.Enable()
            self.cb_manual.Enable()
            self.set_panel_enabled(self.recurrent_panel, False)
            self.set_panel_enabled(self.manual_panel, False)

        self.update_manual_row_enabled_state()

    def set_panel_enabled(self, window, enabled):
        window.Enable(enabled)
        for child in window.GetChildren():
            self.set_panel_enabled(child, enabled)

    def on_manual_row_change(self, event):
        self.update_manual_row_enabled_state()
        self.update_preview()

    def update_manual_row_enabled_state(self):
        manual_active = self.cb_manual.IsChecked()

        for n in range(1, 8):
            off_check = self.manual_off_checks[n]
            off_time = self.manual_off_times[n]
            off_check.Enable(manual_active)
            off_time.Enable(manual_active and off_check.IsChecked())

        for n in range(1, 7):
            on_check = self.manual_on_checks[n]
            on_current = self.manual_on_currents[n]
            on_time = self.manual_on_times[n]
            on_check.Enable(manual_active)
            on_current.Enable(manual_active and on_check.IsChecked())
            on_time.Enable(manual_active and on_check.IsChecked())

    def on_any_input_change(self, event):
        if not self.initialising:
            self.update_preview()
        event.Skip()

    # ------------------------------------------------------------------
    # Parsing, validation, and sequence construction
    # ------------------------------------------------------------------
    def show_warning(self, message):
        wx.MessageBox(message, "Input or safety warning", wx.OK | wx.ICON_WARNING)

    @staticmethod
    def parse_float_from_ctrl(ctrl, name, allow_zero=False, allow_negative=False):
        text = ctrl.GetValue().strip()
        if text == "":
            raise ValueError(f"{name} is empty.")
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"{name} must be a number.")

        if not allow_negative and value < 0:
            raise ValueError(f"{name} must not be negative.")
        if allow_zero:
            if value < 0:
                raise ValueError(f"{name} must be >= 0.")
        else:
            if value <= 0:
                raise ValueError(f"{name} must be > 0.")
        return value

    @staticmethod
    def parse_current_from_ctrl(ctrl, name):
        text = ctrl.GetValue().strip()
        if text == "":
            raise ValueError(f"{name} is empty.")
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"{name} must be a number.")

    def read_global_settings(self):
        compliance_v = self.parse_float_from_ctrl(
            self.tc_compliance,
            "Voltage compliance",
            allow_zero=False,
            allow_negative=False,
        )
        return {
            "com_port": DEFAULT_COM_PORT,
            "baudrate": DEFAULT_BAUDRATE,
            "compliance_v": compliance_v,
            "internal_max_current_ma": INTERNAL_MAX_CURRENT_MA,
        }

    def build_active_sequence(self):
        if self.cb_recurrent.IsChecked():
            return self.build_recurrent_sequence()
        if self.cb_manual.IsChecked():
            return self.build_manual_sequence()
        raise ValueError("Please tick either Recurrent mode or Manual mode first.")

    def build_recurrent_sequence(self):
        initial_off_time = self.parse_float_from_ctrl(
            self.tc_initial_off_time,
            "Initial OFF time",
            allow_zero=True,
            allow_negative=False,
        )
        on_current_ma = self.parse_current_from_ctrl(
            self.tc_recurrent_on_current,
            "Recurrent ON current",
        )
        on_time = self.parse_float_from_ctrl(
            self.tc_recurrent_on_time,
            "Recurrent ON time",
            allow_zero=False,
            allow_negative=False,
        )
        off_time = self.parse_float_from_ctrl(
            self.tc_recurrent_off_time,
            "Recurrent OFF time",
            allow_zero=False,
            allow_negative=False,
        )

        times_text = self.tc_recurrent_times.GetValue().strip()
        if not times_text:
            raise ValueError("Recurrent times is empty.")
        try:
            recurrent_times = int(times_text)
        except ValueError:
            raise ValueError("Recurrent times must be an integer.")
        if recurrent_times <= 0:
            raise ValueError("Recurrent times must be > 0.")

        sequence = []
        if initial_off_time > 0:
            sequence.append({
                "state": "OFF",
                "duration_s": initial_off_time,
                "label": "Initial OFF",
            })

        for n in range(1, recurrent_times + 1):
            sequence.append({
                "state": "ON",
                "current_mA": on_current_ma,
                "duration_s": on_time,
                "label": f"ON {n}",
            })
            sequence.append({
                "state": "OFF",
                "duration_s": off_time,
                "label": f"OFF {n}",
            })

        return sequence

    def build_manual_sequence(self):
        sequence = []

        for n in range(1, 7):
            if self.manual_off_checks[n].IsChecked():
                off_time = self.parse_float_from_ctrl(
                    self.manual_off_times[n],
                    f"{n} OFF time",
                    allow_zero=False,
                    allow_negative=False,
                )
                sequence.append({
                    "state": "OFF",
                    "duration_s": off_time,
                    "label": f"{n} OFF",
                })

            if self.manual_on_checks[n].IsChecked():
                on_current_ma = self.parse_current_from_ctrl(
                    self.manual_on_currents[n],
                    f"{n} ON current",
                )
                on_time = self.parse_float_from_ctrl(
                    self.manual_on_times[n],
                    f"{n} ON time",
                    allow_zero=False,
                    allow_negative=False,
                )
                sequence.append({
                    "state": "ON",
                    "current_mA": on_current_ma,
                    "duration_s": on_time,
                    "label": f"{n} ON",
                })

        if self.manual_off_checks[7].IsChecked():
            off_time = self.parse_float_from_ctrl(
                self.manual_off_times[7],
                "7 OFF time",
                allow_zero=False,
                allow_negative=False,
            )
            sequence.append({
                "state": "OFF",
                "duration_s": off_time,
                "label": "7 OFF",
            })

        if not sequence:
            raise ValueError("Manual mode has no checked OFF/ON steps.")
        return sequence

    def validate_sequence(self, sequence, settings):
        max_current_ma = settings["internal_max_current_ma"]
        for step in sequence:
            if step["duration_s"] <= 0:
                raise ValueError(f"{step['label']} duration must be > 0 s.")
            if step["state"] == "ON":
                current_ma = step["current_mA"]
                if abs(current_ma) > max_current_ma:
                    raise ValueError(
                        f"{step['label']} current {current_ma} mA exceeds the internal safety limit "
                        f"of {max_current_ma} mA. Output will not start. If this current is intentional, "
                        f"increase INTERNAL_MAX_CURRENT_MA in the code after confirming it is safe."
                    )

    # ------------------------------------------------------------------
    # Preview plot and source CSV saving
    # ------------------------------------------------------------------
    def update_preview(self, show_errors=False):
        if not hasattr(self, "ax"):
            return

        try:
            settings = self.read_global_settings()
            sequence = self.build_active_sequence()
            self.validate_sequence(sequence, settings)
            t, y = self.sequence_to_plot_arrays(sequence)
        except Exception as exc:
            self.ax.clear()
            self.ax.set_xlim(0, 1)
            self.ax.set_ylim(0, 1)
            self.ax.set_xlabel("Time / s")
            self.ax.set_ylabel("Source current / mA")
            self.ax.grid(True)
            self.ax.text(0.5, 0.5, "No valid sequence to preview", ha="center", va="center")
            self.figure.tight_layout(pad=1.6)
            self.canvas.draw()
            if show_errors:
                self.show_warning(str(exc))
            return

        self.ax.clear()
        self.ax.step(t, y, where="post")
        self.ax.set_xlabel("Time / s")
        self.ax.set_ylabel("Source current / mA")
        self.ax.grid(True)

        total_time = max(t) if t else 1.0
        max_current = max([abs(val) for val in y] + [1.0])
        self.ax.set_xlim(0, max(total_time, 1.0))
        self.ax.set_ylim(-0.08 * max_current, 1.18 * max_current)
        self.figure.tight_layout(pad=1.6)
        self.canvas.draw()

    @staticmethod
    def sequence_to_plot_arrays(sequence):
        t = [0.0]
        y = [0.0]
        current_time = 0.0

        for step in sequence:
            current_ma = 0.0 if step["state"] == "OFF" else step["current_mA"]
            t.append(current_time)
            y.append(current_ma)
            current_time += step["duration_s"]
            t.append(current_time)
            y.append(current_ma)

        return t, y

    @staticmethod
    def sequence_to_origin_source_rows(sequence):
        rows = []
        current_time = 0.0
        for step_index, step in enumerate(sequence, start=1):
            current_ma = 0.0 if step["state"] == "OFF" else step["current_mA"]
            start_time = current_time
            end_time = current_time + step["duration_s"]
            rows.append({
                "Time_s": f"{start_time:.9g}",
                "Source_Current_mA": f"{current_ma:.9g}",
                "State": step["state"],
                "Step_Label": step["label"],
                "Step_Index": step_index,
            })
            rows.append({
                "Time_s": f"{end_time:.9g}",
                "Source_Current_mA": f"{current_ma:.9g}",
                "State": step["state"],
                "Step_Label": step["label"],
                "Step_Index": step_index,
            })
            current_time = end_time
        return rows

    def on_save_source_csv(self, event):
        try:
            settings = self.read_global_settings()
            sequence = self.build_active_sequence()
            self.validate_sequence(sequence, settings)
            rows = self.sequence_to_origin_source_rows(sequence)
        except Exception as exc:
            self.show_warning(str(exc))
            return

        default_name = f"source_sequence_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        with wx.FileDialog(
            self,
            "Save source-current CSV",
            wildcard="CSV files (*.csv)|*.csv",
            defaultFile=default_name,
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()

        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                fieldnames = ["Time_s", "Source_Current_mA", "State", "Step_Label", "Step_Index"]
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
        except OSError as exc:
            self.show_warning(f"Could not save source CSV:\n{exc}")
            return

        self.log(f"Saved Origin-friendly source CSV: {path}")

    # ------------------------------------------------------------------
    # Parameter save/load
    # ------------------------------------------------------------------
    def collect_parameters(self):
        manual = []
        for n in range(1, 7):
            manual.append({
                "index": n,
                "off_use": self.manual_off_checks[n].IsChecked(),
                "off_time_s": self.manual_off_times[n].GetValue(),
                "on_use": self.manual_on_checks[n].IsChecked(),
                "on_current_mA": self.manual_on_currents[n].GetValue(),
                "on_time_s": self.manual_on_times[n].GetValue(),
            })
        manual.append({
            "index": 7,
            "off_use": self.manual_off_checks[7].IsChecked(),
            "off_time_s": self.manual_off_times[7].GetValue(),
        })

        return {
            "version": "v4_manual_realtime_clean",
            "fixed_com_port": DEFAULT_COM_PORT,
            "baudrate": DEFAULT_BAUDRATE,
            "internal_max_current_mA": INTERNAL_MAX_CURRENT_MA,
            "mode": "recurrent" if self.cb_recurrent.IsChecked() else "manual" if self.cb_manual.IsChecked() else "none",
            "voltage_compliance_V": self.tc_compliance.GetValue(),
            "recurrent": {
                "initial_off_time_s": self.tc_initial_off_time.GetValue(),
                "on_current_mA": self.tc_recurrent_on_current.GetValue(),
                "on_time_s": self.tc_recurrent_on_time.GetValue(),
                "off_time_s": self.tc_recurrent_off_time.GetValue(),
                "times": self.tc_recurrent_times.GetValue(),
            },
            "manual": manual,
        }

    def apply_parameters(self, params):
        self.initialising = True
        try:
            self.tc_compliance.SetValue(str(params.get("voltage_compliance_V", DEFAULT_COMPLIANCE_V)))

            recurrent = params.get("recurrent", {})
            self.tc_initial_off_time.SetValue(str(recurrent.get("initial_off_time_s", "5")))
            self.tc_recurrent_on_current.SetValue(str(recurrent.get("on_current_mA", "1")))
            self.tc_recurrent_on_time.SetValue(str(recurrent.get("on_time_s", "1")))
            self.tc_recurrent_off_time.SetValue(str(recurrent.get("off_time_s", "5")))
            self.tc_recurrent_times.SetValue(str(recurrent.get("times", "3")))

            for n in range(1, 8):
                self.manual_off_checks[n].SetValue(False)
                self.manual_off_times[n].SetValue("")
            for n in range(1, 7):
                self.manual_on_checks[n].SetValue(False)
                self.manual_on_currents[n].SetValue("")
                self.manual_on_times[n].SetValue("")

            for item in params.get("manual", []):
                n = int(item.get("index", 0))
                if 1 <= n <= 7:
                    self.manual_off_checks[n].SetValue(bool(item.get("off_use", False)))
                    self.manual_off_times[n].SetValue(str(item.get("off_time_s", "")))
                if 1 <= n <= 6:
                    self.manual_on_checks[n].SetValue(bool(item.get("on_use", False)))
                    self.manual_on_currents[n].SetValue(str(item.get("on_current_mA", "")))
                    self.manual_on_times[n].SetValue(str(item.get("on_time_s", "")))

            mode = params.get("mode", "manual")
            self.cb_recurrent.Enable()
            self.cb_manual.Enable()
            self.cb_recurrent.SetValue(mode == "recurrent")
            self.cb_manual.SetValue(mode != "recurrent")
        finally:
            self.initialising = False

        self.update_mode_controls()
        self.update_preview()

    def on_save_parameters(self, event):
        default_name = f"keithley_parameters_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with wx.FileDialog(
            self,
            "Save parameters",
            wildcard="JSON files (*.json)|*.json",
            defaultFile=default_name,
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()

        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.collect_parameters(), f, indent=2)
        except OSError as exc:
            self.show_warning(f"Could not save parameters:\n{exc}")
            return

        self.log(f"Saved parameters: {path}")

    def on_load_parameters(self, event):
        with wx.FileDialog(
            self,
            "Load parameters",
            wildcard="JSON files (*.json)|*.json",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()

        try:
            with open(path, "r", encoding="utf-8") as f:
                params = json.load(f)
            self.apply_parameters(params)
        except Exception as exc:
            self.show_warning(f"Could not load parameters:\n{exc}")
            return

        self.log(f"Loaded parameters: {path}")

    # ------------------------------------------------------------------
    # Keithley communication
    # ------------------------------------------------------------------
    @staticmethod
    def write_cmd(ser, command):
        if not command.endswith("\r"):
            command += "\r"
        ser.write(command.encode("ascii"))

    def configure_keithley(self, ser, compliance_v):
        self.write_cmd(ser, "*RST")
        time.sleep(0.2)
        self.write_cmd(ser, ":SOUR:FUNC CURR")
        self.write_cmd(ser, ":SOUR:CURR:MODE FIXED")
        self.write_cmd(ser, ':SENS:FUNC "VOLT"')
        self.write_cmd(ser, ":FORM:ELEM VOLT,CURR")
        self.write_cmd(ser, f":SENS:VOLT:PROT {compliance_v:.9g}")
        self.write_cmd(ser, ":SENS:VOLT:NPLC 0.1")

    def read_voltage_current(self, ser):
        self.write_cmd(ser, ":READ?")
        raw = ser.readline()
        if not raw:
            raw = ser.read(80)
        if not raw:
            raise RuntimeError("No response from Keithley after :READ?.")

        text = raw.decode("ascii", errors="replace").strip()
        parts = [p.strip() for p in text.split(",") if p.strip()]
        if len(parts) < 2:
            raise RuntimeError(f"Could not parse Keithley response: {text!r}")

        voltage_v = float(parts[0])
        current_a = float(parts[1])
        return voltage_v, current_a

    def set_output_off(self):
        try:
            with self.serial_lock:
                if self.active_serial is not None and self.active_serial.is_open:
                    self.write_cmd(self.active_serial, ":OUTP OFF")
                    return
        except Exception as exc:
            self.log(f"Could not turn output off through active connection: {exc}")

        try:
            settings = self.read_global_settings()
            with serial.Serial(
                port=settings["com_port"],
                baudrate=settings["baudrate"],
                parity=serial.PARITY_NONE,
                bytesize=8,
                stopbits=1,
                timeout=SERIAL_TIMEOUT_S,
            ) as ser:
                self.write_cmd(ser, ":OUTP OFF")
        except Exception as exc:
            self.log(f"Could not open serial port to turn output off: {exc}")

    # ------------------------------------------------------------------
    # Running sequence
    # ------------------------------------------------------------------
    def on_start(self, event):
        if self.running:
            self.show_warning("A sequence is already running.")
            return

        try:
            settings = self.read_global_settings()
            sequence = self.build_active_sequence()
            self.validate_sequence(sequence, settings)
        except Exception as exc:
            self.show_warning(str(exc))
            return

        self.update_preview()
        self.data_rows = []
        self.stop_event.clear()
        self.running = True
        self.btn_start.Disable()
        self.btn_stop.Enable()
        self.log("Starting sequence...")

        self.worker_thread = threading.Thread(
            target=self.run_sequence_worker,
            args=(settings, sequence),
            daemon=True,
        )
        self.worker_thread.start()

    def on_stop(self, event):
        self.stop_event.set()
        self.log("Stop requested. Sending output OFF.")
        self.set_output_off()

    def run_sequence_worker(self, settings, sequence):
        start_time = time.time()
        finished_normally = False

        try:
            ser = serial.Serial(
                port=settings["com_port"],
                baudrate=settings["baudrate"],
                parity=serial.PARITY_NONE,
                bytesize=8,
                stopbits=1,
                timeout=SERIAL_TIMEOUT_S,
            )
            with self.serial_lock:
                self.active_serial = ser

            self.configure_keithley(ser, settings["compliance_v"])
            self.thread_log(
                f"Keithley configured: current source, voltage compliance = {settings['compliance_v']} V."
            )

            for step in sequence:
                if self.stop_event.is_set():
                    break

                wx.CallAfter(self.tc_step_status.SetValue, step["label"])

                if step["state"] == "OFF":
                    self.write_cmd(ser, ":OUTP OFF")
                    self.thread_log(f"{step['label']}: output OFF for {step['duration_s']} s")
                    self.add_data_row(
                        start_time=start_time,
                        step=step,
                        source_current_ma=0.0,
                        measured_voltage_v="",
                        measured_current_ma="",
                        note="Output OFF",
                    )
                    self.interruptible_sleep(step["duration_s"])

                elif step["state"] == "ON":
                    current_a = step["current_mA"] * 1e-3
                    self.write_cmd(ser, f":SOUR:CURR:LEV {current_a:.9g}")
                    self.write_cmd(ser, ":OUTP ON")
                    self.thread_log(
                        f"{step['label']}: output ON, source {step['current_mA']} mA for {step['duration_s']} s"
                    )
                    self.run_on_step_measurements(ser, step, start_time)

            if self.stop_event.is_set():
                self.write_cmd(ser, ":OUTP OFF")
                self.thread_log("Sequence stopped by user. Output OFF sent.")
            else:
                finished_normally = True
                self.thread_log("Sequence finished normally.")

        except Exception as exc:
            self.thread_log(f"ERROR: {exc}")
            try:
                with self.serial_lock:
                    if self.active_serial is not None and self.active_serial.is_open:
                        self.write_cmd(self.active_serial, ":OUTP OFF")
                        self.thread_log("Output OFF sent after error.")
            except Exception as off_exc:
                self.thread_log(f"Could not send output OFF after error: {off_exc}")
        finally:
            try:
                with self.serial_lock:
                    if self.active_serial is not None and self.active_serial.is_open:
                        self.active_serial.close()
                    self.active_serial = None
            except Exception:
                pass

            if self.data_rows:
                self.save_run_data_csv()

            wx.CallAfter(self.on_worker_finished, finished_normally)

    def run_on_step_measurements(self, ser, step, start_time):
        duration_s = step["duration_s"]
        step_start = time.time()
        read_count = 0

        while not self.stop_event.is_set():
            if time.time() - step_start >= duration_s:
                break

            try:
                voltage_v, current_a = self.read_voltage_current(ser)
                read_count += 1
                current_ma_measured = current_a * 1e3

                self.add_data_row(
                    start_time=start_time,
                    step=step,
                    source_current_ma=step["current_mA"],
                    measured_voltage_v=voltage_v,
                    measured_current_ma=current_ma_measured,
                    note=f"Live read {read_count} during ON",
                )

                wx.CallAfter(self.tc_measured_voltage.SetValue, f"{voltage_v:.6g}")
                wx.CallAfter(
                    self.tc_step_status.SetValue,
                    f"{step['label']} | live read {read_count}",
                )
            except Exception as exc:
                self.thread_log(f"Measurement warning in {step['label']}: {exc}")
                time.sleep(0.1)

            time.sleep(0.01)

    def interruptible_sleep(self, duration_s):
        end_time = time.time() + duration_s
        while time.time() < end_time:
            if self.stop_event.is_set():
                return
            time.sleep(0.05)

    def add_data_row(self, start_time, step, source_current_ma, measured_voltage_v, measured_current_ma, note):
        row = {
            "Time_s": f"{time.time() - start_time:.9g}",
            "Source_Current_mA": f"{source_current_ma:.9g}" if isinstance(source_current_ma, (int, float)) else source_current_ma,
            "Measured_Voltage_V": f"{measured_voltage_v:.9g}" if isinstance(measured_voltage_v, (int, float)) else measured_voltage_v,
            "Measured_Current_mA": f"{measured_current_ma:.9g}" if isinstance(measured_current_ma, (int, float)) else measured_current_ma,
            "Step_Label": step["label"],
            "State": step["state"],
            "Step_Duration_s": f"{step['duration_s']:.9g}",
            "Timestamp": datetime.now().isoformat(timespec="seconds"),
            "Note": note,
        }
        self.data_rows.append(row)

    def save_run_data_csv(self):
        filename = f"keithley_run_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path = os.path.abspath(filename)
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                fieldnames = [
                    "Time_s",
                    "Source_Current_mA",
                    "Measured_Voltage_V",
                    "Measured_Current_mA",
                    "Step_Label",
                    "State",
                    "Step_Duration_s",
                    "Timestamp",
                    "Note",
                ]
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(self.data_rows)
            self.thread_log(f"Saved run data CSV: {path}")
        except OSError as exc:
            self.thread_log(f"Could not save run data CSV: {exc}")

    def on_worker_finished(self, finished_normally):
        self.running = False
        self.btn_start.Enable()
        self.btn_stop.Enable()
        if finished_normally:
            self.log("Worker finished.")
        else:
            self.log("Worker ended after stop or error.")

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------
    def thread_log(self, message):
        wx.CallAfter(self.log, message)

    def log(self, message):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_box.AppendText(f"[{stamp}] {message}\n")


class KeithleySequenceApp(wx.App):
    def OnInit(self):
        frame = KeithleySequenceFrame()
        frame.Show()
        return True


def main():
    app = KeithleySequenceApp(False)
    app.MainLoop()


if __name__ == "__main__":
    main()
