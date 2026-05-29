# Keithley Current Source Sequence Control

A wxPython desktop GUI for controlling a Keithley source meter through a serial COM port. The program is designed to source current, apply a voltage compliance limit, switch the output ON/OFF according to a planned sequence, and display measured voltage live during ON steps.

This project started from a simple lab control script and was refactored into a sequence-based Keithley current-source controller.

## Main features

- Current-source, voltage-measure Keithley control
- Fixed COM port shown in the GUI as static text
- Editable voltage compliance
- Recurrent sequence mode
- Manual sequence mode
- Manual mode selected by default
- Live measured voltage display during ON steps
- Automatic source-current preview
- Origin-friendly source waveform CSV export
- JSON save/load for GUI parameters
- Hidden internal current safety limit
- STOP button that interrupts the sequence and sends output OFF

## Hardware behavior

The program uses the Keithley as a current source and voltage meter.

ON step:

```text
Set source current
Turn Keithley output ON
Read measured voltage repeatedly while the ON step is running
```

OFF step:

```text
Turn Keithley output OFF
Wait for the OFF duration
```

OFF means real output OFF, not current = 0 mA.

## Important safety constants

Near the top of the Python file, check these constants before use:

```python
DEFAULT_COM_PORT = "COM11"
DEFAULT_BAUDRATE = 19200
DEFAULT_COMPLIANCE_V = 5.0
INTERNAL_MAX_CURRENT_MA = 110.0
```

`DEFAULT_COM_PORT` is fixed in code and shown as static text in the GUI.

`INTERNAL_MAX_CURRENT_MA` is intentionally not shown in the GUI. If a user enters a current above this limit in either recurrent or manual mode, the program should warn and refuse to start. If a higher current is genuinely safe for the connected device, increase this constant in the code after checking the hardware limit.

## Installation

Tested on Windows with Anaconda Python 3.13.

Required packages:

```text
wxPython
pyserial
matplotlib
```

Install with pip:

```cmd
python -m pip install wxPython pyserial matplotlib
```

If PyPI access is blocked on your network, try a mirror:

```cmd
python -m pip install wxPython pyserial matplotlib -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
```

Or install with conda-forge:

```cmd
conda install --override-channels -c conda-forge wxpython pyserial matplotlib
```

## Running the program

From the project folder:

```cmd
python keithley_sequence_control_v4_manual_realtime_clean.py
```

If your main file has a different name, replace the filename in the command.

## PyCharm interpreter setup

Use the same Python where `wxPython` and `pyserial` are installed.

Check your active Python:

```cmd
python -c "import sys; print(sys.executable)"
python -c "import wx; print(wx.version())"
python -c "import serial; print(serial.__version__)"
```

In PyCharm:

```text
File -> Settings -> Project -> Python Interpreter
```

Select the Python executable that passed the checks above.

## GUI overview

### Global settings

Visible fields:

```text
COM port              Static text, fixed in code
Voltage compliance   User-editable voltage compliance, V
Measured voltage      Live measured voltage, V
Step status           Current running step
```

Buttons:

```text
Save CSV (Source)
Save Parameters
Load Parameters
START
STOP
```

### Recurrent mode

Fields:

```text
Initial OFF time / s
Recurrent ON current / mA
Recurrent ON time / s
Recurrent OFF time / s
Recurrent times
```

Sequence generated:

```text
Initial OFF
then repeat N times:
    ON current for ON time
    OFF for OFF time
```

### Manual mode

Manual mode is selected by default.

Available rows:

```text
1st OFF
1st ON
2nd OFF
2nd ON
3rd OFF
3rd ON
4th OFF
4th ON
5th OFF
5th ON
6th OFF
6th ON
7th OFF
```

OFF rows require only a time.

ON rows require a current and a time.

Unticked rows are ignored.

The final output state is controlled by the selected rows. The program does not automatically append a final OFF step. If you want the sequence to end OFF, tick and set `7th OFF`.

## Source-current preview

The preview plot shows the planned source-current waveform.

For plotting:

```text
OFF -> 0 mA
ON -> selected current
```

This is only a visual representation. In the actual Keithley command sequence, OFF is implemented using:

```text
:OUTP OFF
```

The preview updates automatically when inputs or checkboxes change.

## Save CSV (Source)

`Save CSV (Source)` exports the planned source-current waveform in an Origin-friendly format.

CSV columns:

```text
Time_s,Source_Current_mA,State,Step_Label,Step_Index
```

Example:

```csv
Time_s,Source_Current_mA,State,Step_Label,Step_Index
0,0,OFF,1st OFF,1
5,0,OFF,1st OFF,1
5,50,ON,1st ON,2
15,50,ON,1st ON,2
```

This file is for plotting the planned source waveform in Origin. It is not the same as measured voltage data.

## Save and load parameters

`Save Parameters` writes the current GUI settings to a JSON file.

`Load Parameters` restores a saved JSON parameter file.

Saved items include:

```text
voltage compliance
selected mode
recurrent values
manual checkboxes
manual current/time values
```

Not saved:

```text
measured voltage
step status
status log
live measured data
```

## Keithley command logic

Typical setup commands:

```text
*RST
:SOUR:FUNC CURR
:SOUR:CURR:MODE FIXED
:SENS:FUNC "VOLT"
:FORM:ELEM VOLT,CURR
:SENS:VOLT:PROT <voltage_compliance>
:SENS:VOLT:NPLC 0.1
```

ON step commands:

```text
:SOUR:CURR:LEV <current_A>
:OUTP ON
:READ?
```

OFF step command:

```text
:OUTP OFF
```

Current entered in the GUI is in mA. The Keithley command uses A, so the code converts:

```python
current_A = current_mA * 1e-3
```

## Live voltage update

During each ON step, the program repeatedly sends:

```text
:READ?
```

After each response, the GUI measured-voltage field updates immediately.

This is real-time in the practical software sense. The actual update rate is limited by the Keithley model, RS-232 speed, NPLC setting, and command-response time.

## STOP behavior

The STOP button should:

```text
set a stop flag
send :OUTP OFF
interrupt the active sequence
return the GUI to idle state
```

The code should avoid long blocking sleeps. OFF waits and ON live-read loops should regularly check whether STOP was pressed.

## Recommended file structure

```text
.
├── keithley_sequence_control_v4_manual_realtime_clean.py
├── README.md
├── AGENTS.md
├── examples/
│   └── example_parameters.json
└── output/
    ├── planned_source_waveforms/
    └── measured_voltage_logs/
```

This structure is optional but useful for GitHub.

## Common troubleshooting

### `ModuleNotFoundError: No module named 'wx'`

Install wxPython:

```cmd
python -m pip install wxPython
```

### `ModuleNotFoundError: No module named 'serial'`

Install pyserial:

```cmd
python -m pip install pyserial
```

### Cannot open COM port

Check Windows Device Manager:

```text
Device Manager -> Ports (COM & LPT)
```

Confirm that the Keithley is on `COM11`, or change `DEFAULT_COM_PORT` in the code.

### No response from Keithley

Check:

```text
COM port
baudrate
RS-232 cable
Keithley communication mode
serial timeout
whether another program is already using the COM port
```

### Current exceeds internal max

The program is protecting the connected device. Check the typed current. If the higher current is truly safe, edit:

```python
INTERNAL_MAX_CURRENT_MA = 110.0
```

Only increase this after checking the device and wiring limits.

## Development notes

Important coding principles:

- Keep hardware safety checks before `:OUTP ON`
- Do not silently clip current
- Do not edit GUI widgets directly from a worker thread
- Use `wx.CallAfter` for GUI updates from the worker thread
- Use `SetValue()` for live value fields
- Use `AppendText()` only for logs
- Close serial ports in `finally` blocks
- Keep CSV files simple for Origin

## Disclaimer

This program controls real laboratory hardware. Verify all current limits, voltage compliance values, wiring, and Keithley settings before connecting sensitive devices.
