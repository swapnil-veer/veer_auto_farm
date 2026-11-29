"""MicroPython SIM service with explicit periodic background polling."""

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
        self._pending_lock = _thread.allocate_lock() if _thread else None
        self._poll_interval_sec = 60
        self._polling = False
        self._worker_started = False
        self.last_poll_error = None

    def set_message_handler(self, handler):
        """Register the authorized-message callback used by the application."""
        self._message_handler = handler

    def poll(self):
        """Poll once when background polling is not running."""
        if self._polling:
            raise RuntimeError("Do not call poll() while background polling runs")
        self._poll_once()

    def start_background_polling(self, interval_sec=60):
        """Start one worker that polls while synchronous command execution runs.

        Call after registering the handler. A stopped service instance cannot
        be restarted; construct a new instance for a new lifecycle.
        """
        if _thread is None or not hasattr(_thread, "start_new_thread"):
            raise RuntimeError("This MicroPython build does not provide _thread")
        if self._polling:
            return
        if self._worker_started:
            raise RuntimeError("A stopped SIM service cannot be restarted")

        interval_sec = float(interval_sec)
        if interval_sec <= 0:
            raise ValueError("SMS polling interval must be greater than zero")

        self._poll_interval_sec = interval_sec
        self._polling = True
        self._worker_started = True
        try:
            _thread.start_new_thread(self._poll_loop, ())
        except Exception:
            self._polling = False
            self._worker_started = False
            raise

    def stop_background_polling(self):
        """Ask the worker to stop after its current poll or sleep completes."""
        self._polling = False

    def _poll_loop(self):
        while self._polling:
            try:
                self._poll_once()
            except Exception as exc:
                # Keep running; unacknowledged SMS remain in modem storage.
                self.last_poll_error = str(exc)
            if self._polling:
                time.sleep(self._poll_interval_sec)
        self._polling = False

    def _poll_once(self):
        try:
            for message in self.modem.read_unread_sms():
                sms_id = message["id"]
                reference = message["reference"]
                if self._contains_pending(sms_id):
                    continue

                if not self.authorizer.is_authorized(message["sender"]):
                    # Remove unauthorized messages so they are not reconsidered.
                    self.modem.delete_sms(reference)
                    continue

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
            self.last_poll_error = None
        except Exception as exc:
            self.last_poll_error = str(exc)
            raise

    def _contains_pending(self, sms_id):
        self._lock_pending()
        try:
            return sms_id in self._pending_sms
        finally:
            self._unlock_pending()

    def _store_pending(self, sms_id, reference, record):
        self._lock_pending()
        try:
            self._pending_sms[sms_id] = record
            self._pending_references[sms_id] = reference
        finally:
            self._unlock_pending()

    def get_authorized_unprocessed(self):
        """Return a snapshot with the same plain-dict shape as the Pi service."""
        self._lock_pending()
        try:
            return [dict(record) for record in self._pending_sms.values()]
        finally:
            self._unlock_pending()

    def mark_processed(self, sms_id):
        """Acknowledge success by deleting the SMS from modem storage."""
        return self._delete_and_resolve(sms_id)

    def mark_failed(self, sms_id, error=None):
        """Match the Pi service's terminal failure acknowledgment."""
        return self._delete_and_resolve(sms_id)

    def send_sms(self, phone, message, rel_sms_id=None):
        """Send once and return the modem's immediate result."""
        return self.modem.send_sms(phone, message)

    def _deliver_pending(self):
        if self._message_handler is None:
            return
        pending = self.get_authorized_unprocessed()
        if pending:
            self._message_handler(pending)

    def _delete_and_resolve(self, sms_id):
        self._lock_pending()
        try:
            reference = self._pending_references.get(sms_id)
        finally:
            self._unlock_pending()
        if reference is None:
            return None

        if not self.modem.delete_sms(reference):
            raise OSError("Could not delete processed SMS {}".format(sms_id))

        self._lock_pending()
        try:
            self._pending_references.pop(sms_id, None)
            return self._pending_sms.pop(sms_id, None)
        finally:
            self._unlock_pending()

    def _lock_pending(self):
        if self._pending_lock:
            self._pending_lock.acquire()

    def _unlock_pending(self):
        if self._pending_lock:
            self._pending_lock.release()
