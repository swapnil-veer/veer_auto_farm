# ESP SIM800L SMS support

This package is an ESP-side starting point for the `sim800l-plugin` branch. It
does not change the Raspberry Pi path: Pi continues to use Gammu, its current
SMS service, and database-backed sender authorization.

## Boundaries

- `sim800_at.py` performs the small set of SIM800 operations needed by ESP
  firmware using an injected MicroPython UART.
- `contracts.py` defines the normalized incoming SMS and immediate outgoing
  send-result dictionaries.
- `phone_allowlist.py` loads a persistent local phone allowlist. It caches the
  loaded values in RAM, but authorization is backed by the filesystem and
  fails closed if neither the primary nor backup file is valid.
- `service.py` provides the same list-of-dictionaries delivery callback and
  `mark_processed(sms_id)` acknowledgment API as the Pi service.
- Firmware owns UART pin/baud setup and supplies pump/power adapters. Command
  parsing and safety behavior use the shared controller through
  `src/esp_composition.py`.

## Allowlist file

The default path is `/config/authorized_phones.json`:

```json
{"phones": ["+911234567890"]}
```

Create the file during device setup, then construct `PhoneAllowlist`. A false
return from `load()` means the device has no authorized SMS senders. Call
`replace([...])` only from the setup/configuration flow when changing the
allowlist; it writes a temporary file and retains a backup for recovery.

## UART use

Create the board-specific UART in firmware and pass it to `SIM800AT`. For
example, on a MicroPython board the caller supplies a configured
`machine.UART(...)` instance. The driver does not assume UART number, pins, or
baud rate because these vary by ESP board and SIM800L carrier.

Call `initialize()` before using the modem. `read_unread_sms()` returns entries
with `id`, `sender`, `text`, `reference`, and `received_at`. The `id` is the
application identity used for deduplication; `reference` is the modem storage
index used by `delete_sms(reference)` after the application accepts or rejects
the message. `send_sms(recipient, text)` returns `{"sent": bool,
"error": str-or-None}` for the immediate modem result. A successful result
means the modem accepted the send operation, not that the recipient received
the message.

Construct `EspSIMService(modem, allowlist)` after modem setup and register the
same handler used by the application with `set_message_handler(handler)`. To
continue receiving commands while synchronous pump execution is running, start
periodic polling after registering the handler:

```python
sim_service.start_background_polling(interval_sec=60)
```

The interval defaults to 60 seconds to match the Pi configuration. On firmware
without `_thread`, a cooperative poll hook must also run during active command
execution; polling only from an outer loop will pause while the current
synchronous command runs. Use either manual polling or background polling for
one service instance; create a new instance to restart a stopped worker. The
most recent background error is available in `last_poll_error`. MicroPython
documents `_thread` as experimental even though the ESP32 build has been
confirmed for this project. The callback receives a list of SMS dictionaries with the
same keys as the Pi repository result: `id`, `sender`, `message`, `status`,
`user_id`, and `created_at`. On ESP, `id` is a stable
message identity derived from its modem reference, sender, receive timestamp,
and text; `user_id` and `created_at` are `None`.

The handoff is ordinary in-process Python lists and dictionaries; it does not
serialize SMS records to JSON. JSON is used only for the separately persisted
phone allowlist file.

## Shared controller startup

`src/esp_composition.py` wires the existing command engine, safety policy,
local command store, and `MainController` to injected ESP hardware and this SIM
service. Initialize the modem and hardware adapters first, then start and poll
the returned application from the firmware loop:

```python
import time

from esp_composition import compose_esp_application
from esp_sms.phone_allowlist import PhoneAllowlist
from esp_sms.service import EspSIMService

# `modem` is a configured SIM800AT instance; `allowlist` is a loaded
# PhoneAllowlist. Board-specific UART and GPIO setup stays in firmware.
modem.initialize()
allowlist = PhoneAllowlist()
sim_service = EspSIMService(modem, allowlist)
app = compose_esp_application(
    pump_gpio=pump_gpio,
    power_gpio=power_gpio,
    sim_service=sim_service,
    current_sensor=current_sensor,  # optional; pass None when absent
)
app.start()

while True:
    app.poll()
    time.sleep_ms(100)
```

`app.start()` registers the application handler before starting the SIM worker.
The command scheduler and power monitor use the cooperative poll path; while a
command runs, the SIM worker continues checking for incoming SMS. The pump relay
is set off before configuration and queued commands are loaded.

For firmware startup, `esp_main.py` provides `_PumpGPIO` and `_PowerGPIO`
adapters plus `build_application()` and `run_forever()`. Copy `esp_main.py`,
`esp_sms/`, and the files in the deployment list below to the device filesystem.
Upload `esp_firmware_main.py` as `/main.py` to auto-start the application at
boot. Its default pin map targets an ESP32-DevKitC V4 populated with an
ESP32-WROOM-32:

| Signal | GPIO |
| --- | ---: |
| Pump relay control | 26 |
| Green / yellow / red phase inputs | 34 / 35 / 36 |
| SIM800L UART2 TX / RX | 17 / 16 |

The default polarity is active-low for the relay and active-high for phase
inputs. Change the board map only when the chosen interface hardware requires
different levels or pins. Phase-sense circuitry must provide isolated, 3.3 V
logic-level outputs to the ESP32; do not connect mains signals to GPIO pins.
GPIO34–36 are input-only, which suits phase inputs. The UART wiring crosses
TX-to-RX and RX-to-TX between ESP32 and modem. Confirm carrier-board labels and
the actual interface circuit before field wiring.

An alternate pin map can still be passed to `run_forever()`:

```python
import esp_main

esp_main.run_forever()  # Uses esp_main.DEFAULT_BOARD
```

`runtime` can override the allowlist, command store, and configuration paths.
The relay is configured to its off level as soon as its adapter is created.
Startup rejects missing or duplicate GPIO assignments and invalid
UART/polarity settings; it cannot identify a different carrier board or verify
the external electrical interface.

### ESP filesystem files

Preserve these directories and copy only these shared runtime files under
`/src/`; Pi web, database, migration, and Gammu modules are not part of this
composition:

```text
/main.py                              (copy esp_firmware_main.py)
/esp_main.py
/esp_sms/__init__.py
/esp_sms/contracts.py
/esp_sms/phone_allowlist.py
/esp_sms/service.py
/esp_sms/sim800_at.py
/src/main_controller.py
/src/config/__init__.py
/src/config/app_config.py
/src/config/config_loader.py
/src/domain/__init__.py
/src/domain/commands.py
/src/domain/safety.py
/src/infrastructure/__init__.py
/src/infrastructure/local_command_store.py
/src/services/__init__.py
/src/services/command_engine.py
/src/services/command_events.py
/src/services/command_scheduler.py
/src/services/command_store.py
/src/services/current_monitoring_service.py
/src/services/notifier.py
/src/services/phase_monitor.py
/src/services/pump_context.py
/src/services/pump_service.py
/src/services/runtime_support.py
/src/services/saftey_policy_manager.py
/src/services/sms_notifier.py
/src/services/system_state.py
/src/services/null_services/__init__.py
/src/services/null_services/null_current_monitoring_service.py
```

## Current limits

- SMS is read in SIM800 text mode; multipart SMS reassembly is not implemented.
- Outgoing text is currently restricted to ASCII. Confirm encoding behavior
  against the deployed SIM800L firmware before supporting other alphabets.
- The AT implementation needs validation with the specific UART wiring,
  carrier board, SIM, and network before field use.

