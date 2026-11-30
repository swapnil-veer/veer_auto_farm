# Controller wiring reference

This document records the current software pin assignments for the Pi and the
ESP reference board. It covers logic-level signals only. Use suitable isolated
phase-detection and relay-driver hardware; never connect mains voltage to a Pi
or ESP GPIO.

## Raspberry Pi

The Pi pin numbers below use BCM numbering and the standard 40-pin header
physical positions. The GPIO assignments come from `src/infrastructure/gpio_seed.py`.

```mermaid
flowchart LR
    phase[Isolated 3-phase detector<br/>3.3 V logic outputs] -->|Green: active-low| pg[BCM 17<br/>header pin 11]
    phase -->|Yellow: active-high| py[BCM 27<br/>header pin 13]
    phase -->|Red: active-high| pr[BCM 22<br/>header pin 15]
    pg --> pi[Pi controller]
    py --> pi
    pr --> pi
    pi -->|BCM 24 / pin 18<br/>LOW = off, HIGH = on| relay[Pump relay driver]
    pi -->|BCM 14 TX / pin 8<br/>BCM 15 RX / pin 10| modem[SIM800L UART<br/>/dev/serial0]
    pi -. optional I2C .-> lcd[LCD<br/>SDA BCM 2 / pin 3<br/>SCL BCM 3 / pin 5]
```

| Function | BCM GPIO | 40-pin header position | Software behavior |
| --- | ---: | ---: | --- |
| Pump relay control | 24 | 18 | LOW off; HIGH on |
| Green phase | 17 | 11 | Active-low |
| Yellow phase | 27 | 13 | Active-high |
| Red phase | 22 | 15 | Active-high |
| SIM800L UART TX | 14 | 8 | Pi TX to modem RX |
| SIM800L UART RX | 15 | 10 | Pi RX from modem TX |
| Optional LCD SDA | 2 | 3 | I2C data |
| Optional LCD SCL | 3 | 5 | I2C clock |

The SIM service configures Gammu to use `/dev/serial0`. UART availability and
console configuration must match the installed Pi OS. Verify modem UART voltage
compatibility and use level translation where required.

## ESP32 reference board

Target: ESP32-DevKitC V4 populated with ESP32-WROOM-32. The GPIO map matches
`src/esp_main.py` `DEFAULT_BOARD`.

```mermaid
flowchart LR
    phase[Isolated 3-phase detector<br/>3.3 V logic outputs] -->|Green| g[GPIO 34]
    phase -->|Yellow| y[GPIO 35]
    phase -->|Red| r[GPIO 36]
    g --> esp[ESP32-WROOM-32<br/>DevKitC V4]
    y --> esp
    r --> esp
    esp -->|GPIO 26<br/>LOW = on, HIGH = off| relay[Active-low pump relay driver]
    esp -->|GPIO 17 TX| modem[SIM800L UART]
    modem -->|TX to GPIO 16 RX| esp
```

| Function | ESP GPIO | Software behavior |
| --- | ---: | --- |
| Pump relay control | 26 | Active-low; add hardware bias so reset state is off |
| Green phase | 34 | Active-high logic input |
| Yellow phase | 35 | Active-high logic input |
| Red phase | 36 | Active-high logic input |
| SIM800L UART TX | 17 | ESP TX to modem RX |
| SIM800L UART RX | 16 | Modem TX to ESP RX |

GPIO34–36 are input-only on the ESP32 and have no internal pull-up/down
resistors, so the phase-detection outputs must provide defined logic levels.
Phase inputs must be electrically isolated and limited to ESP32-safe logic
levels. Provide an external fail-safe bias so the relay remains off while the
ESP is resetting or its GPIO is high-impedance. Check SIM800L UART voltage levels
and use a suitable level translator where required. Power the modem from a
supply that meets its carrier-board requirements; do not power it from an ESP
GPIO.

The module is not the complete physical board: use the DevKitC V4 header labels
and verify the purchased carrier board matches this reference before wiring.
The official board guides document the [Raspberry Pi 40-pin header](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html)
and [ESP32-DevKitC V4 layout](https://docs.espressif.com/projects/esp-idf/en/v5.1.2/esp32/hw-reference/esp32/get-started-devkitc.html).

To auto-start this profile, upload `esp_firmware_main.py` to the device as
`/main.py`, along with `esp_main.py`, the complete `esp_sms/` package, and the
shared runtime files under `/src/`.

## Reserved Pi pins

`gpio_seed.py` also configures BCM 23 as `relay_dry_run` and BCM 11 as
`bypass_switch`, but the current runtime code does not consume either signal.
They are omitted from the operational wiring above until their behavior is
implemented and agreed.
