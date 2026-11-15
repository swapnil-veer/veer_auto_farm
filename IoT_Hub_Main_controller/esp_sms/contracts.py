"""Small data contracts shared by ESP SMS components.

Plain dictionaries keep this module compatible with MicroPython and avoid
runtime dependencies such as dataclasses or the Pi application's models.
"""


def incoming_sms(sender, text, reference):
    """Build a normalized incoming SMS envelope.

    ``reference`` is the modem's storage index and is used to delete the SMS
    only after the caller has finished processing it.
    """
    return {
        "sender": sender,
        "text": text,
        "reference": reference,
    }


def send_result(sent, error=None):
    """Build the immediate result returned by an outgoing SMS attempt."""
    return {
        "sent": bool(sent),
        "error": error,
    }

