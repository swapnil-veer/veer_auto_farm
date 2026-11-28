"""Small data contracts shared by ESP SMS components.

Plain dictionaries keep this module compatible with MicroPython and avoid
runtime dependencies such as dataclasses or the Pi application's models.
"""


def incoming_sms(sender, text, reference, received_at=None):
    """Build a normalized incoming SMS envelope.

    ``reference`` is the modem's storage index and is used to delete the SMS
    only after the caller has finished processing it. ``id`` stays stable for
    this received message even if the modem later reuses that storage index.
    """
    # SIM800 text mode reports its receive timestamp to second precision.
    # Include content as two SMS from one sender can arrive in the same second
    # and the modem can reuse a storage index. This is an application identity,
    # separate from the modem reference used for deletion.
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
    """Build the immediate result returned by an outgoing SMS attempt."""
    return {
        "sent": bool(sent),
        "error": error,
    }

