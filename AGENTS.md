# AGENTS.md

## Purpose for Codex and future coding agents

This repository contains a wxPython GUI program for controlling a Keithley source meter through a serial COM port. The program is intended for lab use where the Keithley sources current, applies a voltage compliance limit, measures voltage, and runs user-defined ON/OFF current sequences.

The current working design is based on a lab example file named `LD_control.py`, but the new program is no longer laser-diode-specific. Do not reintroduce red/green laser logic, optical power calculations, or laser current labels unless explicitly requested.

The intended main script name is currently assumed to be:

```text
keithley_sequence_control_v4_manual_realtime_clean.py
```

If the actual script name differs, keep the logic below but adjust filenames in documentation and comments.

## High-level behavior

The GUI should support two sequence modes:

1. Recurrent mode
2. Manual mode

Manual mode must be selected by default when the program opens.

Only one mode can be active at a time. The GUI uses checkboxes rather than radio buttons. The inactive mode checkbox should be unticked and disabled while one mode is selected. The user can switch modes by unticking the currently selected mode first.

OFF always means real Keithley output OFF:

```text
:OUTP OFF
```

ON always means source the selected current and turn output ON:

```text
:SOUR:CURR:LEV <current_A>
:OUTP ON
```

During ON, the program should repeatedly read voltage from the Keithley as fast as the instrument and serial communication can reasonably respond. There should be no user-editable voltage read interval or voltage sample interval in the GUI.

## Current GUI specification

### Global settings area

Keep the global settings compact and clear.

Visible fields:

```text
COM port              COM11 fixed in code
Voltage compliance   editable, units V
Measured voltage      read-only live display, units V
Step status           read-only current step label
```

Do not show these fields in the GUI:

```text
Max allowed current
Measured current
Voltage sample interval
Voltage read interval
```

### Internal constants

Keep these constants near the top of the script:

```python
DEFAULT_COM_PORT = "COM11"
DEFAULT_BAUDRATE = 19200
DEFAULT_COMPLIANCE_V = 5.0
INTERNAL_MAX_CURRENT_MA = 110.0
```

The COM port is intentionally fixed in code. The GUI should show it as static text, not a text input.

The internal max current is intentionally hidden from the GUI. If a user enters an ON current above this limit in recurrent or manual mode, the program must not start. It should display a warning such as:

```text
Input current exceeds INTERNAL_MAX_CURRENT_MA = 110.0 mA.
If this is genuinely safe for your device, increase INTERNAL_MAX_CURRENT_MA in the code after checking the hardware limit.
```

Do not silently clip the current. This is the required safety behavior.

### Buttons

Keep all buttons on one row.

Required buttons:

```text
Save CSV (Source)
Save Parameters
Load Parameters
START
STOP
```

Do not include an `Update preview` button. The source preview should update automatically whenever relevant GUI inputs or checkboxes change.

The STOP button label should be exactly:

```text
STOP
```

Internally, STOP must interrupt the running sequence and send:

```text
:OUTP OFF
```

The STOP button must be responsive during OFF waits and during ON live-read loops. Avoid long blocking sleeps in the GUI thread.

### Text to remove from GUI

Do not include development explanation sentences in the GUI, including:

```text
Choose one mode only. Untick the selected mode before switching.
OFF sends :OUTP OFF, ON sources the selected current and measures voltage.
OFF rows need only time. ON rows need current and time. Unticked rows are ignored.
```

The GUI should be self-explanatory from the labels.

## Recurrent mode logic

Recurrent mode fields:

```text
Initial OFF time / s
Recurrent ON current / mA
Recurrent ON time / s
Recurrent OFF time / s
Recurrent times
```

Generated sequence:

```text
Initial OFF for initial_off_time
repeat recurrent_times:
    ON at recurrent_on_current for recurrent_on_time
    OFF for recurrent_off_time
```

If `initial_off_time` is 0, it may be omitted from the generated sequence. Other durations must be greater than 0. Recurrent times must be a positive integer.

Example:

```text
Initial OFF time = 5 s
ON current = 50 mA
ON time = 10 s
OFF time = 20 s
Times = 3
```

Sequence:

```text
OFF 5 s
ON 50 mA 10 s
OFF 20 s
ON 50 mA 10 s
OFF 20 s
ON 50 mA 10 s
OFF 20 s
```

## Manual mode logic

Manual mode must be selected by default.

Manual mode contains 13 separately tickable events:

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

Each OFF row has:

```text
Use checkbox
Time / s
```

Each ON row has:

```text
Use checkbox
Current / mA
Time / s
```

Unticked rows are ignored. If a row is ticked, all required fields in that row must be valid. OFF time must be greater than 0. ON time must be greater than 0. ON current must be numeric and must satisfy:

```python
abs(on_current_mA) <= INTERNAL_MAX_CURRENT_MA
```

Manual sequence order is fixed. Even if some rows are unticked, the selected rows are appended in this order:

```text
1st OFF, 1st ON, 2nd OFF, 2nd ON, ..., 6th OFF, 6th ON, 7th OFF
```

Do not automatically add a final OFF step. The user explicitly controls the final state by ticking or not ticking `7th OFF`.

## Internal sequence representation

Both recurrent and manual modes should produce the same internal sequence format. This is important because execution, preview, and CSV export should not care which mode generated the sequence.

Recommended representation:

```python
sequence = [
    {
        "state": "OFF",
        "duration_s": 5.0,
        "label": "1st OFF",
    },
    {
        "state": "ON",
        "current_mA": 50.0,
        "duration_s": 10.0,
        "label": "1st ON",
    },
]
```

Rules:

```text
OFF steps must not contain a required current value.
ON steps must contain current_mA.
Every step must contain duration_s and label.
```

## Source-current preview logic

The preview plot is the planned source current versus time.

For plotting only:

```text
OFF step -> 0 mA
ON step -> current_mA
```

This does not mean OFF is implemented as sourcing 0 mA. OFF must still be implemented as `:OUTP OFF`.

The preview should update automatically when:

```text
mode checkbox changes
manual row checkbox changes
any time/current text field changes
voltage compliance changes if validation depends on it
parameters are loaded
```

Do not show warning dialogs during every partial keystroke. For preview updates, fail silently and show a neutral message such as:

```text
No valid sequence to preview
```

Only show warning dialogs on explicit actions such as START or Save CSV.

## Origin-friendly source CSV export

`Save CSV (Source)` should export the planned source-current sequence in a format that is easy to import into Origin.

Use a simple CSV with one header row and numeric columns first:

```text
Time_s,Source_Current_mA,State,Step_Label,Step_Index
```

Recommended rows should represent step edges so that Origin can plot a step waveform.

Example for OFF 5 s then ON 50 mA for 10 s:

```text
Time_s,Source_Current_mA,State,Step_Label,Step_Index
0,0,OFF,1st OFF,1
5,0,OFF,1st OFF,1
5,50,ON,1st ON,2
15,50,ON,1st ON,2
```

Use plain comma-separated values. Avoid merged headers, comments above the header, multi-line metadata blocks, or exotic encodings. Use UTF-8.

If additional metadata is desired, save it in a separate JSON parameter file rather than placing it at the top of the CSV.

## Parameter save/load logic

Add two buttons:

```text
Save Parameters
Load Parameters
```

Use JSON for parameters. It should save:

```text
voltage compliance
selected mode
recurrent fields
manual checkboxes
manual current/time values
```

It should not save:

```text
measured voltage
step status
status log text
live voltage data
```

Recommended JSON shape:

```json
{
  "version": 1,
  "voltage_compliance_V": 5.0,
  "selected_mode": "manual",
  "recurrent": {
    "initial_off_time_s": "5",
    "on_current_mA": "1",
    "on_time_s": "1",
    "off_time_s": "5",
    "times": "3"
  },
  "manual": {
    "off": {
      "1": {"use": true, "time_s": "5"},
      "2": {"use": false, "time_s": ""}
    },
    "on": {
      "1": {"use": true, "current_mA": "50", "time_s": "10"},
      "2": {"use": false, "current_mA": "", "time_s": ""}
    }
  }
}
```

When loading parameters, update the GUI fields, update mode selection, enable/disable rows correctly, and refresh the preview.

## Keithley setup logic

Use current source and voltage measure mode.

Recommended SCPI commands during setup:

```text
*RST
:SOUR:FUNC CURR
:SOUR:CURR:MODE FIXED
:SENS:FUNC "VOLT"
:FORM:ELEM VOLT,CURR
:SENS:VOLT:PROT <compliance_V>
:SENS:VOLT:NPLC 0.1
```

The exact command support may depend on the Keithley model. The existing lab example uses similar Keithley serial commands, including `:SOUR:FUNC CURR`, `:SENS:FUNC "VOLT"`, `:SENS:VOLT:PROT`, `:SOUR:CURR:LEV`, `:OUTP ON`, `:OUTP OFF`, and `:READ?`.

## Execution logic

Do not run long sequences directly in the wxPython button event handler. Use a worker thread so the GUI remains responsive.

Required state variables:

```python
self.running
self.stop_event
self.worker_thread
self.active_serial
self.serial_lock
```

START behavior:

```text
1. Build active sequence.
2. Validate all inputs.
3. If validation fails, show warning and do not open Keithley output.
4. Configure Keithley.
5. Start worker thread.
6. During worker thread, update GUI only through wx.CallAfter.
```

STOP behavior:

```text
1. Set stop_event.
2. Send :OUTP OFF as soon as possible.
3. Let worker thread exit safely.
4. Close serial connection.
5. Re-enable START button.
```

OFF step behavior:

```text
send :OUTP OFF
update Step status
wait for duration using interruptible loop
```

ON step behavior:

```text
set source current in A
send :OUTP ON
update Step status
while ON duration has not elapsed and stop_event is not set:
    send :READ?
    parse voltage/current
    update measured voltage display live
    append data row for measured data CSV if such logging is enabled
```

Current conversion:

```python
current_A = current_mA * 1e-3
```

## Real-time voltage display

The user requested live voltage update, not a user-chosen read interval. Therefore:

```text
Do not show voltage read interval.
Do not show voltage sample interval.
Do not ask user for read frequency.
```

Implementation should repeatedly call `:READ?` during ON and update the GUI immediately after each successful read. This is practically real-time within the limits of the Keithley, serial speed, NPLC setting, and communication latency.

If the read loop is too aggressive or causes instability, add a small internal sleep such as:

```python
time.sleep(0.02)
```

Do not expose this as a GUI parameter unless the user asks.

## Measured data logging

The program may log live voltage readings to a run-data CSV. This is separate from `Save CSV (Source)`.

Recommended run data fields:

```text
Relative_Time_s,Timestamp,Step_Label,State,Source_Current_mA,Measured_Voltage_V
```

Do not show measured current in the GUI, but it may be stored internally if needed. If storing it, keep it in CSV as an optional column:

```text
Measured_Current_mA
```

## Layout and resizability

The user found the side-by-side layout hard to see. Future layout improvement should make left and right panels manually resizable.

Use `wx.SplitterWindow` if possible:

```python
splitter = wx.SplitterWindow(parent)
splitter.SplitVertically(left_panel, right_panel, sashPosition=700)
splitter.SetMinimumPaneSize(350)
splitter.SetSashGravity(0.45)
```

The user should be able to drag the vertical divider between controls and preview/log.

If using a splitter, ensure:

```text
left panel remains scrollable
right panel shows the source preview clearly
status log remains visible
manual table can scroll vertically
```

## Coding style requirements

Prefer clear, simple, maintainable code over compact code.

Avoid hidden behavior. Safety-related behavior must be obvious in variable names, warnings, and comments.

Use descriptive names:

```python
build_manual_sequence
build_recurrent_sequence
validate_sequence
configure_keithley
run_sequence_worker
send_output_off
save_source_csv
save_parameters
load_parameters
```

Do not use the old laser-specific names:

```python
LD_select
optical_power_cal
OnLD_on
OnLD_off
```

Do not reintroduce unused imports from the old lab example unless needed.

Avoid editing the GUI from the worker thread directly. Use:

```python
wx.CallAfter(...)
```

Use `SetValue()` for GUI output fields rather than `AppendText()` unless the field is explicitly a log.

## Safety notes for future edits

This software can control real lab hardware. Changes must be conservative.

Do not:

```text
silently clip over-limit current
turn output ON before validation passes
leave output ON after STOP
block the GUI thread during a long run
add automatic final OFF unless the user explicitly asks
change COM port defaults without noting it
```

Do:

```text
validate before opening output
show clear warnings
keep STOP responsive
close serial ports in finally blocks
make CSV output simple and traceable
keep parameter files human-readable
```

## Suggested manual tests after edits

Run these tests without connecting sensitive hardware, or with the Keithley output disconnected where appropriate.

1. Launch test

```text
Program opens.
Manual mode is selected by default.
COM port shows static COM11 text.
No max current field is visible.
No measured current field is visible.
No voltage sample/read interval field is visible.
```

2. Manual preview test

```text
Tick 1st OFF, time 5.
Tick 1st ON, current 50, time 10.
Preview updates automatically.
CSV Source export contains step-edge rows.
```

3. Safety test

```text
Tick 1st ON, current 120, time 10.
START should show a warning about INTERNAL_MAX_CURRENT_MA = 110.0 mA.
Keithley output must not turn ON.
```

4. Parameter test

```text
Set several manual rows.
Save Parameters.
Clear fields or restart program.
Load Parameters.
All fields, checkboxes, and mode state should restore correctly.
Preview should update.
```

5. STOP test

```text
Start a long ON or OFF step.
Click STOP.
Program sends :OUTP OFF and returns to idle without waiting for the full duration.
```

6. Live voltage test

```text
During ON, measured voltage field changes live.
Step status shows the active step.
The GUI remains responsive.
```
