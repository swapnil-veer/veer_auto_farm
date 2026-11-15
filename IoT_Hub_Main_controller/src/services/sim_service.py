# services/sim_service.py
import threading
import time
from datetime import datetime
from logging_config import logger
from database.models.sms_log import SmsLog, SmsStatus

class SIMService:
    def __init__(
        self,
        modem,
        user_repo,
        sms_repo,
        event_emitter,
        system_state,
        poll_interval=60,
    ):
        self.modem = modem
        self.user_repo = user_repo
        self.sms_repo = sms_repo
        self.event_emitter = event_emitter
        self.system_state = system_state
        self.poll_interval = poll_interval

        self.logger = logger


        self._running = False
        self._thread = None
        self._message_handler = None
        self._pending_sms = {}
        self._recovery_complete = False

    def set_message_handler(self, handler):
        """Register the application callback for authorized SMS batches."""
        self._message_handler = handler

    def start(self):
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(name="SIM servise", target=self._loop, daemon=True)
        self._thread.start()

        self.logger.info("SIMService started")

    def set_sim_status(self, status:bool):
        if self.get_sim_status() == status:
            return

        self.system_state.update_sim_status(status)
        self.event_emitter.emit(event_type  = "SIM_STATUS", data = {"sim_status" : status})
    

    def get_sim_status(self):
        return self.system_state.snapshot()["sim_status"]

    def set_signal_strength(self, signal):
        if self.get_signal_strength() == signal:
            return
        self.system_state.update_signal_strength(signal)
        self.event_emitter.emit(event_type  = "SIGNAL_STRENGTH", data = {"signal_strength" : signal})


    def get_signal_strength(self):
        return self.system_state.snapshot()["signal_strength"]

    def _check_connection(self):
        sim_status = self.modem.check_connection()
        self.set_sim_status(sim_status)

    def _check_signal(self):
        signal = self.modem.get_signal_strength() or 0
        self.set_signal_strength(signal)

    def _loop(self):
        while self._running:
            try:
                # Load durable work once after startup. If the database is
                # temporarily unavailable, retry recovery on a later service
                # cycle; after success, normal delivery is event-driven.
                if not self._recovery_complete:
                    self._recover_unprocessed_sms()

                self._check_connection()
                self._check_signal()

                # Only process SMS if connected
                if self.get_sim_status():
                    self.sync_incoming_sms()

                self._dispatch_pending_sms()
            except Exception as e:
                self.logger.exception(f"SIMService loop error: {e}")

            time.sleep(self.poll_interval)

    def _recover_unprocessed_sms(self):
        """Load durable authorized work once, rather than polling it forever."""
        pending = self.get_authorized_unprocessed(limit=None)
        for sms in pending:
            self._pending_sms[sms["id"]] = sms
        self._recovery_complete = True

    def _queue_authorized_sms(self, sms):
        self._pending_sms[sms["id"]] = sms

    def _dispatch_pending_sms(self):
        if not self._message_handler or not self._pending_sms:
            return

        # The handler receives the same list-of-dicts contract used by the
        # ESP plugin. Acknowledgment methods remove resolved entries locally.
        batch = list(self._pending_sms.values())
        try:
            self._message_handler(batch)
        except Exception:
            self.logger.exception("Authorized SMS handler failed; delivery retained")

# --------------------------------------------------------------------------
# FETCH INCOMING SMS(RESTORED LOGIC)
# --------------------------------------------------------------------------

    def sync_incoming_sms(self):
        """
        Read SMS > store > mark status > save authorized messages to db 
        """
        raw_messages = self.modem.read_all_sms()

        for sms_list in raw_messages:
            sms = sms_list[0]
            phone = sms["Number"]
            message = sms["Text"].strip()

            sms_log = self.sms_repo.log_incoming(phone, message)
            user_id = self.sms_repo.get_user(phone)

            if user_id:
                self.logger.info(f"SMS received From {phone} AUTHORIZED")
                authorized_sms = self.mark_authorized(
                    sms_id=sms_log["id"], user_id=user_id
                )
                if authorized_sms is None:
                    raise RuntimeError(
                        "Could not persist authorization for SMS {}".format(
                            sms_log["id"]
                        )
                    )
                self._queue_authorized_sms(authorized_sms)
            else:
                self.mark_unauthorized(sms_id=sms_log["id"])

            self.modem.delete_sms(sms["Folder"], sms["Location"])

    def send_sms(self, phone, message, rel_sms_id=None):
        try:
            self.modem.send_sms(phone, message)
        except Exception as e:
            try:
                self.sms_repo.log_outgoing(
                    phone=phone,
                    message=message,
                    status=SmsStatus.FAILED,
                    error=str(e),
                    rel_sms_id=rel_sms_id
                )
            except Exception:
                self.logger.exception("Could not log failed outgoing SMS")
            return {"sent": False, "error": str(e)}
        else:
            try:
                user_id = self.sms_repo.get_user(phone)
                self.sms_repo.log_outgoing(
                    phone=phone, 
                    message=message, 
                    status=SmsStatus.SENT, 
                    error=None, 
                    rel_sms_id=rel_sms_id, 
                    user_id=user_id
                )
            except Exception as e:
                self.logger.exception(e)
            else:
                self.logger.info(f"SMS {message} sent to phone {phone}")
            return {"sent": True, "error": None}


    def get_authorized_unprocessed(self, limit=5):
        """Return the authorized, unprocessed SMS records from persistence."""
        return self.sms_repo.get_sms_logs(
            status=SmsStatus.AUTHORIZED, 
            is_processed=False, 
            order_by="created_at",
            limit=limit,
            )

    def mark_authorized(self, sms_id, user_id=None):
        "This will mark sms is authorized in db"
        fields = {
            "status": SmsStatus.AUTHORIZED,
            "is_authorized": True,
            "processed_at" : datetime.utcnow(),
        }

        if user_id is not None:
            fields["user_id"] = user_id

        return self.sms_repo.update_sms(
            sms_id=sms_id,
            **fields
        )

    def mark_unauthorized(self, sms_id):
        "This will mark sms is un-authorized in db"
        fields = {
            "status": SmsStatus.UNAUTHORIZED,
            "is_authorized": False,
            "processed_at" : datetime.utcnow(),
        }
        return self.sms_repo.update_sms(
            sms_id=sms_id,
            **fields
        )

    def mark_processed(self, sms_id):
        fields = {
            "status": SmsStatus.PROCESSED,
            "is_processed": True,
            "processed_at" : datetime.utcnow(),
        }

        updated = self.sms_repo.update_sms(
            sms_id=sms_id,
            **fields
        )
        if updated is None:
            raise RuntimeError("SMS {} could not be marked processed".format(sms_id))
        self._pending_sms.pop(sms_id, None)
        return updated

    def mark_failed(self, sms_id, error=None):
        fields = {
            "status": SmsStatus.FAILED,
            "processed_at" : datetime.utcnow(),
            "error_info": error[:500] if error else "SMS processing failed",
        }
        
        updated = self.sms_repo.update_sms(
            sms_id=sms_id,
            **fields
        )
        if updated is None:
            raise RuntimeError("SMS {} could not be marked failed".format(sms_id))
        self._pending_sms.pop(sms_id, None)
        return updated


    
