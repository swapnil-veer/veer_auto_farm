"""Minimal SIM800 SMS/registration driver for a MicroPython UART.

The UART is injected so board-specific pin and baud configuration stays in
the firmware entry point. The driver intentionally implements only the AT
operations required by the SMS plugin; it is not a Gammu replacement.
"""

import time

try:
    import _thread
    _allocate_lock = _thread.allocate_lock
except ImportError:
    try:
        import threading
        _allocate_lock = threading.Lock
    except ImportError:
        _allocate_lock = None



def incoming_sms(sender, text, reference, received_at=None):
    """Build the normalized incoming SMS dictionary used by the plugin."""
    sms_id = "sim800:{}:{}:{}:{}".format(
        reference, received_at or "", sender, text
    )
    return {
        "id": sms_id,
        "sender": sender,
        "text": text,
        "reference": reference,
        "received_at": received_at,
    }


def send_result(sent, error=None):
    """Build the immediate result dictionary for an SMS send attempt."""
    return {"sent": bool(sent), "error": error}


class SIM800AT:
    def __init__(self, uart, command_timeout_ms=3000, prompt_timeout_ms=5000):
        self.uart = uart
        self.command_timeout_ms = command_timeout_ms
        self.prompt_timeout_ms = prompt_timeout_ms
        self._command_lock = _allocate_lock() if _allocate_lock else None

    def initialize(self):
        """Configure text-mode SMS and verify that the modem responds."""
        self._command("AT", timeout_ms=self.command_timeout_ms)
        self._command("ATE0", timeout_ms=self.command_timeout_ms)
        self._command('AT+CMGF=1', timeout_ms=self.command_timeout_ms)
        self._command('AT+CSCS="IRA"', timeout_ms=self.command_timeout_ms)
        return True

    def is_registered(self):
        response = self._command("AT+CREG?", timeout_ms=self.command_timeout_ms)
        for line in response.splitlines():
            if line.startswith("+CREG:"):
                values = line.split(":", 1)[1].strip().split(",")
                status = values[-1].strip() if values else ""
                return status in ("1", "5")
        return False

    def signal_quality(self):
        response = self._command("AT+CSQ", timeout_ms=self.command_timeout_ms)
        for line in response.splitlines():
            if line.startswith("+CSQ:"):
                value = line.split(":", 1)[1].split(",", 1)[0].strip()
                try:
                    quality = int(value)
                except ValueError:
                    return None
                if quality == 99:
                    return None
                # SIM800 reports RSSI in 0..31; expose the raw value so callers
                # do not mistake it for a percentage.
                return quality
        return None

    def read_unread_sms(self):
        """Return unread SMS envelopes without deleting modem storage entries."""
        response = self._command(
            'AT+CMGL="REC UNREAD"', timeout_ms=self.command_timeout_ms
        )
        messages = []
        current = None

        for line in response.splitlines():
            if line.startswith("+CMGL:"):
                if current is not None:
                    messages.append(current)
                current = self._parse_cmgl_header(line)
            elif current is not None and line not in ("OK", "ERROR"):
                if current["text"]:
                    current["text"] += "\n" + line
                else:
                    current["text"] = line

        if current is not None:
            messages.append(current)

        return [
            incoming_sms(
                item["sender"],
                item["text"],
                item["reference"],
                item["received_at"],
            )
            for item in messages
        ]

    def delete_sms(self, reference):
        """Delete one modem-stored SMS by its storage index."""
        response = self._command(
            "AT+CMGD={}".format(int(reference)),
            timeout_ms=self.command_timeout_ms,
        )
        return "OK" in response and "ERROR" not in response

    def send_sms(self, recipient, text):
        """Attempt one SMS send and return its immediate result."""
        if self._command_lock:
            self._command_lock.acquire()
        try:
            return self._send_sms_locked(recipient, text)
        finally:
            if self._command_lock:
                self._command_lock.release()

    def _send_sms_locked(self, recipient, text):
        recipient = str(recipient).strip()
        if not recipient or any(char in recipient for char in '\r\n"'):
            return send_result(False, "invalid recipient")
        try:
            text = str(text).encode("ascii").decode("ascii")
        except (UnicodeError, AttributeError):
            return send_result(False, "SMS text must use supported ASCII characters")

        try:
            self._drain_input()
            self._write('AT+CMGS="{}"\r'.format(recipient))
            prompt = self._read_response(
                timeout_ms=self.prompt_timeout_ms,
                terminal_tokens=(">", "ERROR"),
            )
            if ">" not in prompt:
                return send_result(False, self._error_text(prompt, "SMS prompt timeout"))

            self._write(str(text))
            self._write_byte(26)  # Ctrl-Z submits the SMS body.
            response = self._read_response(
                timeout_ms=60000,
                terminal_tokens=("OK", "ERROR"),
            )
            if self._has_terminal(response, ("OK",)) and not self._has_terminal(
                response, ("ERROR",)
            ):
                return send_result(True)
            return send_result(False, self._error_text(response, "SMS send failed"))
        except Exception as exc:
            return send_result(False, str(exc))

    def _parse_cmgl_header(self, line):
        # Expected text-mode form:
        # +CMGL: <index>,"REC UNREAD","<sender>",,"<timestamp>"
        # A timestamp itself contains a comma, so split only outside quotes.
        fields = self._split_at_fields(line.split(":", 1)[1].strip())
        if len(fields) < 3:
            raise ValueError("Malformed +CMGL response: {}".format(line))
        reference = int(fields[0].strip())
        sender = fields[2].strip().strip('"')
        received_at = fields[4].strip().strip('"') if len(fields) > 4 else None
        return {
            "reference": reference,
            "sender": sender,
            "received_at": received_at,
            "text": "",
        }

    def _split_at_fields(self, value):
        fields = []
        field = ""
        quoted = False
        for char in value:
            if char == '"':
                quoted = not quoted
            elif char == "," and not quoted:
                fields.append(field)
                field = ""
            else:
                field += char
        fields.append(field)
        return fields

    def _command(self, command, timeout_ms=None):
        if self._command_lock:
            self._command_lock.acquire()
        try:
            return self._command_locked(command, timeout_ms)
        finally:
            if self._command_lock:
                self._command_lock.release()

    def _command_locked(self, command, timeout_ms=None):
        self._drain_input()
        self._write(command + "\r")
        response = self._read_response(
            timeout_ms or self.command_timeout_ms,
            terminal_tokens=("OK", "ERROR"),
        )
        if not self._has_terminal(response, ("OK",)) or self._has_terminal(
            response, ("ERROR",)
        ):
            raise OSError(self._error_text(response, "AT command failed: " + command))
        return response

    def _read_response(self, timeout_ms, terminal_tokens):
        buffer = ""
        started = self._ticks_ms()
        terminal_seen_at = None
        while self._ticks_diff(self._ticks_ms(), started) < timeout_ms:
            chunk = self._read_available()
            if chunk:
                buffer += chunk
                terminal_seen_at = (
                    self._ticks_ms() if self._has_terminal(buffer, terminal_tokens) else None
                )
            elif terminal_seen_at is not None:
                # Allow trailing modem bytes to arrive after a terminal line.
                # This also avoids treating an SMS body line equal to "OK" as
                # the end of an AT+CMGL response in the common case.
                if self._ticks_diff(self._ticks_ms(), terminal_seen_at) >= 100:
                    return buffer
            self._sleep_ms(10)
        return buffer

    def _has_terminal(self, response, terminal_tokens):
        lines = response.replace("\r", "").split("\n")
        for token in terminal_tokens:
            if token == ">":
                if ">" in response:
                    return True
            elif any(line.strip() == token for line in lines):
                return True
        return False

    def _read_available(self):
        available = self.uart.any()
        if not available:
            return ""
        data = self.uart.read(available)
        if not data:
            return ""
        if isinstance(data, bytes):
            return data.decode("utf-8", "ignore")
        return str(data)

    def _drain_input(self):
        # Discard stale boot banners or responses before issuing a new command.
        while self.uart.any():
            self.uart.read(self.uart.any())

    def _write(self, value):
        if isinstance(value, str):
            value = value.encode()
        self.uart.write(value)

    def _write_byte(self, value):
        self.uart.write(bytes((value,)))

    def _ticks_ms(self):
        ticks = getattr(time, "ticks_ms", None)
        if ticks:
            return ticks()
        return int(time.time() * 1000)

    def _ticks_diff(self, end, start):
        diff = getattr(time, "ticks_diff", None)
        if diff:
            return diff(end, start)
        return end - start

    def _sleep_ms(self, milliseconds):
        sleep_ms = getattr(time, "sleep_ms", None)
        if sleep_ms:
            sleep_ms(milliseconds)
        else:
            time.sleep(milliseconds / 1000.0)

    def _error_text(self, response, fallback):
        for line in response.splitlines():
            if line.startswith("+CMS ERROR:") or line == "ERROR":
                return line
        return fallback

