"""MicroPython-side SMS service implementing the application handoff API.

The firmware may call ``poll()`` from its main loop or start periodic background
polling. Authorized messages remain in SIM800 storage until the application
acknowledges them with ``mark_processed`` or ``mark_failed``.
"""

import time

try:
    import _thread
except ImportError:
    _thread = None


class EspSIMService:
    def __init__(self, modem, authorizer):
        self.modem = modem
        self.authorizer = authorizer
        self._message_handler = None
        self._pending_sms = {}
        self._pending_references = {}
        self._poll_interval_sec = 60
        self._polling = False
        self._poll_thread_id = None
        self._poll_generation = 0
        self._poll_error = None
        self._poll_lock = _thread.allocate_lock() if _thread else None
        self._poll_active = False

    def set_message_handler(self, handler):
        """Register the application callback used by the Pi SIMService too."""
        self._message_handler = handler

    def poll(self):
        """Discover and deliver unread SMS; safe against overlapping polls."""
        if self._poll_lock:
            self._poll_lock.acquire()
        try:
            if self._poll_active:
                return
            self._poll_active = True
        finally:
            if self._poll_lock:
                self._poll_lock.release()

        try:
            for message in self.modem.read_unread_sms():
                sms_id = message["id"]
                reference = message["reference"]
                if self._contains_pending(sms_id):
                    continue

                if not self.authorizer.is_authorized(message["sender"]):
                    # Unauthorized messages are terminally rejected and removed
                    # so they are not reconsidered every poll.
                    self.modem.delete_sms(reference)
                    continue

                # Match SMSRepository.get_sms_logs keys used by the Pi path.
                record = {
                    "id": sms_id,
                    "sender": message["sender"],
                    "message": message["text"],
                    "status": "authorized",
                    "user_id": None,
                    "created_at": None,
                }
                self._store_pending(sms_id, reference, record)

            self._deliver_pending()
            self._poll_error = None
        except Exception as exc:
            self._poll_error = str(exc)
            raise
        finally:
            if self._poll_lock:
                self._poll_lock.acquire()
            self._poll_active = False
            if self._poll_lock:
                self._poll_lock.release()

    def start_background_polling(self, interval_sec=60):
        """Poll periodically on ``_thread`` while command execution is busy.

        Call after registering the message handler. Keep manual ``poll()`` as
        the fallback for ports built without MicroPython thread support.
        """
        if _thread is None or not hasattr(_thread, "start_new_thread"):
            raise RuntimeError(
                "MicroPython _thread support is unavailable; background SMS "
                "polling requires a cooperative poll hook during command execution"
            )
        if self._polling:
            return
        interval_sec = float(interval_sec)
        if interval_sec <= 0:
            raise ValueError("SMS polling interval must be greater than zero")

        self._poll_interval_sec = interval_sec
        self._poll_generation += 1
        generation = self._poll_generation
        self._polling = True
        try:
            self._poll_thread_id = _thread.start_new_thread(
                self._poll_loop, (generation,)
            )
        except Exception:
            self._polling = False
            raise

    def stop_background_polling(self):
        """Ask the polling thread to stop after its current operation."""
        self._polling = False
        self._poll_generation += 1

    def get_poll_error(self):
        """Return the most recent background polling error, if any."""
        return self._poll_error

    def _poll_loop(self, generation):
        while self._polling and generation == self._poll_generation:
            try:
                self.poll()
            except Exception:
                # Keep the worker alive; pending SMS remain on the SIM for retry.
                pass
            if self._polling:
                time.sleep(self._poll_interval_sec)
        if generation == self._poll_generation:
            self._polling = False
            self._poll_thread_id = None

    def _contains_pending(self, sms_id):
        if self._poll_lock:
            self._poll_lock.acquire()
        try:
            return sms_id in self._pending_sms
        finally:
            if self._poll_lock:
                self._poll_lock.release()

    def _store_pending(self, sms_id, reference, record):
        if self._poll_lock:
            self._poll_lock.acquire()
        try:
            self._pending_sms[sms_id] = record
            self._pending_references[sms_id] = reference
        finally:
            if self._poll_lock:
                self._poll_lock.release()

    def get_authorized_unprocessed(self):
        """Return the in-memory authorized list using the shared dict shape."""
        if self._poll_lock:
            self._poll_lock.acquire()
        try:
            return [dict(record) for record in self._pending_sms.values()]
        finally:
            if self._poll_lock:
                self._poll_lock.release()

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
        if self._message_handler is None:
            return
        # A failed callback leaves items pending. Their SIM storage entries
        # remain available for another delivery attempt on the next poll.
        pending = self.get_authorized_unprocessed()
        if pending:
            self._message_handler(pending)

    def _delete_and_resolve(self, sms_id):
        if self._poll_lock:
            self._poll_lock.acquire()
        try:
            reference = self._pending_references.get(sms_id)
        finally:
            if self._poll_lock:
                self._poll_lock.release()
        if reference is None:
            return None
        deleted = self.modem.delete_sms(reference)
        if not deleted:
            raise OSError("Could not delete processed SMS {}".format(sms_id))
        if self._poll_lock:
            self._poll_lock.acquire()
        try:
            self._pending_references.pop(sms_id, None)
            return self._pending_sms.pop(sms_id, None)
        finally:
            if self._poll_lock:
                self._poll_lock.release()

