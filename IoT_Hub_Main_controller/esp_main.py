"""MicroPython firmware entry point for the ESP controller.

Upload this file as ``/main.py`` to auto-start the default reference board
profile. Copy ``esp_sms/`` and the required shared runtime files under ``/src/``
as listed in ``esp_sms/README.md``. Other boards can call ``run_forever`` with
their own pin map from a custom entry point.
"""

import sys
import time


# Reference wiring for ESP32-DevKitC V4 populated with ESP32-WROOM-32.
# Phase pins are input-only GPIOs; UART2 uses pins available on WROOM-32.
DEFAULT_BOARD = {
    "pump_pin": 26,
    "relay_active_low": True,
    "power_pins": {"green": 34, "yellow": 35, "red": 36},
    "power_active_high": True,
    "uart_id": 2,
    "uart_tx_pin": 17,
    "uart_rx_pin": 16,
    "baudrate": 9600,
}


def _add_src_to_path(src_path):
    if src_path not in sys.path:
        sys.path.insert(0, src_path)


def _validate_board(board):
    required = (
        "pump_pin",
        "power_pins",
        "uart_id",
        "uart_tx_pin",
        "uart_rx_pin",
    )
    missing = [name for name in required if name not in board]
    if missing:
        raise ValueError("board configuration missing: {}".format(missing))

    power_pins = board["power_pins"]
    if not isinstance(power_pins, dict):
        raise ValueError("power_pins must map green, yellow, and red to GPIOs")
    required_power = ("green", "yellow", "red")
    if set(power_pins) != set(required_power):
        raise ValueError("power_pins must contain only green, yellow, and red")

    gpio_numbers = [board["pump_pin"]]
    gpio_numbers.extend(power_pins[name] for name in required_power)
    gpio_numbers.extend((board["uart_tx_pin"], board["uart_rx_pin"]))
    if any(type(number) is not int for number in gpio_numbers):
        raise ValueError("GPIO assignments must be integer pin numbers")
    if len(set(gpio_numbers)) != len(gpio_numbers):
        raise ValueError("pump, power-sense, and UART GPIOs must be distinct")
    if type(board["uart_id"]) is not int:
        raise ValueError("uart_id must be an integer")
    baudrate = board.get("baudrate", 9600)
    if type(baudrate) is not int or baudrate <= 0:
        raise ValueError("baudrate must be greater than zero")
    for option in ("relay_active_low", "power_active_high"):
        if option in board and type(board[option]) is not bool:
            raise ValueError("{} must be a boolean".format(option))


class _PumpGPIO:
    def __init__(self, machine, pin_number, active_low):
        self.active_low = bool(active_low)
        self.on_level = 0 if self.active_low else 1
        self.off_level = 1 - self.on_level
        self.pin = machine.Pin(
            pin_number,
            machine.Pin.OUT,
            value=self.off_level,
        )

    def on(self):
        self.pin.value(self.on_level)

    def off(self):
        self.pin.value(self.off_level)

    def is_on(self):
        return self.pin.value() == self.on_level


class _PowerGPIO:
    def __init__(self, machine, pin_numbers, active_high):
        self.active_high = bool(active_high)
        self.pins = {
            name: machine.Pin(pin_number, machine.Pin.IN)
            for name, pin_number in pin_numbers.items()
        }
        missing = {"green", "yellow", "red"} - set(self.pins)
        if missing:
            raise ValueError("power_pins missing: {}".format(sorted(missing)))

    def read(self):
        return {
            name: (pin.value() == (1 if self.active_high else 0))
            for name, pin in self.pins.items()
        }


def build_application(board=None, runtime=None, machine_module=None, src_path="/src"):
    """Initialize hardware and return the composed app without starting it.

    Required ``board`` keys: ``pump_pin``, ``power_pins`` (green/yellow/red),
    ``uart_id``, ``uart_tx_pin``, and ``uart_rx_pin``. Optional keys are
    ``relay_active_low`` (default true), ``power_active_high`` (default true),
    and ``baudrate`` (default 9600).
    """
    board = dict(DEFAULT_BOARD if board is None else board)
    if "power_pins" in board:
        board["power_pins"] = dict(board["power_pins"])
    _validate_board(board)
    if machine_module is None:
        import machine as machine_module

    _add_src_to_path(src_path)

    from esp_composition import compose_esp_application
    from esp_sms.phone_allowlist import PhoneAllowlist
    from esp_sms.service import EspSIMService
    from esp_sms.sim800_at import SIM800AT

    runtime = runtime or {}
    pump_gpio = _PumpGPIO(
        machine_module,
        board["pump_pin"],
        board.get("relay_active_low", True),
    )
    power_gpio = _PowerGPIO(
        machine_module,
        board["power_pins"],
        board.get("power_active_high", True),
    )

    uart = machine_module.UART(
        board["uart_id"],
        baudrate=board.get("baudrate", 9600),
        tx=machine_module.Pin(board["uart_tx_pin"]),
        rx=machine_module.Pin(board["uart_rx_pin"]),
    )
    modem = SIM800AT(uart)
    modem.initialize()

    allowlist = PhoneAllowlist(
        path=runtime.get("allowlist_path", "/config/authorized_phones.json")
    )
    sim_service = EspSIMService(modem, allowlist)
    return compose_esp_application(
        pump_gpio=pump_gpio,
        power_gpio=power_gpio,
        sim_service=sim_service,
        current_sensor=runtime.get("current_sensor"),
        command_store_path=runtime.get("command_store_path", "/commands.json"),
        config_path=runtime.get(
            "config_path", "/config/last_known_good_config.json"
        ),
        default_duration=runtime.get("default_duration", 0),
        sms_poll_interval_sec=runtime.get("sms_poll_interval_sec", 60),
    )


def run_forever(board=None, runtime=None, machine_module=None, src_path="/src"):
    """Start the app and service commands until firmware shutdown/interrupt."""
    app = build_application(
        board,
        runtime=runtime,
        machine_module=machine_module,
        src_path=src_path,
    )
    app.start()
    try:
        while True:
            app.poll()
            time.sleep_ms(100)
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()


if __name__ == "__main__":
    run_forever()

