# Readme

# **SpecAC-HT Control System**

## **Overview**

SpecAC-HT controls six LED channels and a fan in each plant growth chamber. The Tkinter desktop app maps USB serial numbers to chamber numbers and runs the lighting schedules using the host computer’s local clock.

When you apply a setting, the app converts each channel’s percentage to a duty value from 0 to 4095. It queues one `SETALL` command with all six values on that chamber’s serial connection. The RP2040 firmware writes those values to the PCA9685 over I²C. A separate `FAN_SET` command controls the fan PWM output on the RP2040.

The firmware saves the most recent LED and fan outputs on the board and restores them on boot. Closing the desktop app stops schedule changes and leaves the last outputs in effect. Scanning rebuilds the desktop controls with default values, so export your settings before rescanning if you want to reuse them. A fresh scan displays editable setpoints initialized to zero for all six LED channels.

### Features

- **Multi-Channel LED Control**: Independent control of 6 LED channels (UV, Far Red, Red, White, Green, Blue)
- **Multiple Chamber Support**: Control up to 16 individual growth chambers
- **Scheduling Capability**: Set automatic ON/OFF cycles for each chamber
- **Fan Control**: Manage airflow with adjustable fan speed settings
- **Settings Management**: Export and import configuration settings
- **Chamber Mapping**: Persistent mapping between hardware and chamber numbers

## **Hardware Requirements**

- **Microcontroller**: Seeed Studio XIAO RP2040 boards
- **PWM Controller**: PCA9685 16-channel PWM controller modules
- **LEDs**: Multi-channel LED arrays (UV, Far Red, Red, White, Green, Blue)
- **Fans**: DC cooling fans with PWM speed control and tachometer feedback
- **Power Supply**: 5V for microcontroller and suitable power for LED arrays

## **Software Requirements**

- **Microcontroller**: MicroPython (>=1.19)
- **Host Computer**: Python 3.7+ with the following packages:
    - tkinter
    - pyserial
    - json
    - threading

## **Installation**

### Microcontroller Setup

1. Flash MicroPython onto XIAO RP2040 boards
2. Upload the microcontroller code files using `rshell`:
    
    ```r
    main.py
    pca9685.py
    ```
    
3. Connect the PCA9685 to the RP2040's I2C pins (SDA and SCL)
4. Connect LEDs to the corresponding PCA9685 channels
5. Connect fan PWM and tachometer pins

### Host Software Setup

1. Clone the repository
    
    ```sh
    git clone https://github.com/Ajwaldsouza/SpecAC-HT.git
    cd SpecAC-HT
    ```
    
2. Use a Python installation with Tkinter support. Install pySerial with the interpreter you will use to start the app.
    
    ```sh
    python3 -m pip install pyserial
    ```
    
3. Update the chamber-to-serial mapping (if needed):
    - Edit `microcontroller/microcontroller_serial.txt` to match your chamber numbering
4. Launch the control software:
    
    ```sh
    python3 host/led_control_gui.py
    ```
    

## **Usage Guide**

### Initial Setup

1. Start the LED Control GUI application
2. The app scans at startup. Click "Scan" to repeat discovery
3. The interface will show each detected chamber with individual controls

### Controlling LEDs

1. For each chamber, adjust the intensity (0-100%) for each LED channel
2. Click "Apply" to send the settings to that chamber
3. Use "Apply All" to update all chambers at once
4. Click "All Lights OFF" to hold every LED channel at zero, including during scheduled changes and rescans. Click "All Lights ON" to reapply the current entries and schedule windows

### Scheduling

1. Enter the ON and OFF times for a channel as four digits (for example, `2000` and `0800` for an overnight window)
2. Check "En" to use that channel’s times. The app reads the times when you toggle this checkbox
3. Click "Start Scheduler" and leave the app running for automatic transitions. The ON minute is included and the OFF minute is excluded. Equal times select the full day

### Fan Control

1. Adjust the fan speed percentage in the "Fan Controls" section
2. Click "Apply Fans" to update all chambers
3. Use "Turn Fans ON/OFF" to toggle all fans

### Saving/Loading Settings

1. Use "Export" to save the current configuration
2. Use "Import" to load a previously saved configuration

## **Project Structure**

```r
specac-ht/
├── microcontroller/
│   ├── main.py                # MicroPython code for XIAO RP2040
│   ├── pca9685.py             # PCA9685 PWM driver
│   └── microcontroller_serial.txt  # Chamber to serial number mapping
├── host/
│   └── led_control_gui.py     # GUI application for controlling the system
└── README.md
```

## **Chamber Mapping**

The system maps serial numbers to chamber numbers using the `microcontroller_serial.txt` file with the format:

```r
chamber_number:serial_number
```

For example:

```r
1:4150323038323713000a8f9b56034378
2:4150323038323710003e0d9b56034378
```

When boards are detected without a mapping entry, they will be assigned a temporary ID (1000+) and a warning will be displayed.

## **Scheduling**

The system supports independent scheduling for each LED channel:

- **Time Format**: Enter times in HHMM format (e.g., 0800 for 8:00 AM)
- **Per-Channel Control**: Each LED channel can have its own ON/OFF schedule
- **Visual Indicators**: Active channels are highlighted in green, inactive in red
- **Enable/Disable**: Use the checkbox to activate scheduling for each channel

## **Troubleshooting**

- **No Boards Detected**: Ensure the XIAO RP2040 boards are connected via USB and have the correct firmware
- **Communication Errors**: Check USB connections and verify the microcontroller is running properly
- **LED Not Responding**: Verify the wiring between the PCA9685 and LED channels
- **Fan Not Responding**: Check PWM and tachometer connections
- **Invalid Time Format**: Ensure times are entered in HHMM format (e.g., 0800, 1730)
- **Settings Not Applying**: Use the "Apply" button for individual chambers or "Apply All" for all chambers

---

### Code by Jamie Lawson and Ajwal Dsouza

Developed using Github Co-pilot in Visual Studio Code