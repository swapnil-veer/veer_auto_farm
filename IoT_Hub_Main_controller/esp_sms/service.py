"""MicroPython-side SMS service implementing the application handoff API.

The firmware calls ``poll()`` from its main loop. Authorized messages remain
in SIM800 storage until the application acknowledges them with
``mark_processed`` or ``mark_failed``.
"""


class EspSIMService:
    def __init__(self, modem, authorizer):
        self.modem = modem
        self.authorizer = authorizer
        self._message_handler = None
        self._pending_sms = {}
        self._pending_references = {}

    def set_message_handler(self, handler):
        """Register the application callback used by the Pi SIMService too."""
        self._message_handler = handler

    def poll(self):
        """Discover and deliver unread SMS; call regularly from firmware."""
        for message in self.modem.read_unread_sms():
            sms_id = message["id"]
            reference = message["reference"]
            if sms_id in self._pending_sms:
                continue

            if not self.authorizer.is_authorized(message["sender"]):
                # Unauthorized messages are terminally rejected and removed
                # from modem storage so they are not reconsidered every poll.
                self.modem.delete_sms(reference)
                continue

            # Match the keys returned by SMSRepository.get_sms_logs on Pi.
            self._pending_sms[sms_id] = {
                "id": sms_id,
                "sender": message["sender"],
                "message": message["text"],
                "status": "authorized",
                "user_id": None,
                "created_at": None,
            }
            self._pending_references[sms_id] = reference

        self._deliver_pending()

    def get_authorized_unprocessed(self):
        """Return the in-memory authorized list using the shared dict shape."""
        return list(self._pending_sms.values())

    def mark_processed(self, sms_id):
        """Acknowledge success by deleting the SMS from modem storage."""
        return self._delete_and_resolve(sms_id)

    def mark_failed(self, sms_id, error=None):
        """Match Pi's terminal FAILED status by rejecting the modem SMS."""
        return self._delete_and_resolve(sms_id)

    def send_sms(self, phone, message, rel_sms_id=None):
        """Send once and return the modem's immediate result."""
        return self.modem.send_sms(phone, message)

    def _deliver_pending(self):
        if self._message_handler is None or not self._pending_sms:
            return
        # A failed callback leaves items pending. Their SIM storage entries
        # remain available for another delivery attempt on the next poll.
        self._message_handler(self.get_authorized_unprocessed())

    def _delete_and_resolve(self, sms_id):
        reference = self._pending_references.get(sms_id)
        if reference is None:
            return None
        deleted = self.modem.delete_sms(reference)
        if not deleted:
            raise OSError("Could not delete processed SMS {}".format(sms_id))
        self._pending_references.pop(sms_id, None)
        return self._pending_sms.pop(sms_id, None)

