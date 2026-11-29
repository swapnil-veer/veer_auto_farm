#main_controller.py
import re
from domain.commands import CommandType
from services.runtime_support import logger

class MainController:
    """
    Application coordinator:
    - Parses incoming user intents (SMS, HTTP, etc.)
    - Creates commands through the configured command store
    - Requests execution control via CommandEngine
    - Builds human-readable responses
    - Handles domain events
    """

    def __init__(
        self,
        scheduler,
        command_engine,
        power_service,
        sim_service,
        notifier,
        system_state,
        default_duration=0,
    ):
        self.scheduler = scheduler
        self.command_engine = command_engine
        self.power_service = power_service
        self.sim_service = sim_service
        self.notifier = notifier
        self.system_state = system_state
        self.default_duration = default_duration
        self.logger = logger
        self.sim_service.set_message_handler(self.process_authorized_sms)

    # ------------------------------------------------------------------
    # Incoming SMS / API entry point
    # ------------------------------------------------------------------

    def handle_incoming_sms(
        self,
        sender,
        text,
        sms_id=None,
        user_id=None,
        ):
        """
        Parse incoming SMS text and trigger system intent.
        Returns optional reply text.
        """

        text = text.strip()

        # ALL OFF
        if re.search(r"\bALL\s*OFF\b", text, re.IGNORECASE):
            self.command_engine._create_command(
            CommandType.DELETE_ALL,
            sender,
            sms_id,
            user_id,
            )
            return None

        # OFF / STOP
        if re.search(r"\b(OFF|STOP|SHUT\s*DOWN)\b", text, re.IGNORECASE):
            self.command_engine.request_manual_stop()
            self.command_engine._create_command(
            CommandType.DELETE_ONE,
            sender,
            sms_id,
            user_id,
            )
            return None

        # STATUS
        if re.search(r"\bSTATUS\b", text, re.IGNORECASE):
            return self._build_status_response()

        # AUTO
        if re.search(r"\bAUTO\b", text, re.IGNORECASE):
            self.command_engine._create_command(
            CommandType.AUTO_ON,
            sender,
            sms_id,
            user_id,
            )
            self.scheduler.wakeup()
            return None

        # MANUAL ON
        if re.search(r"\b(ON|START)\b", text, re.IGNORECASE):
            minutes = self._extract_minutes(text) or self.default_duration
            self.command_engine._create_command(
            ctype=CommandType.MANUAL_ON,
            sender=sender,
            sms_id=sms_id,
            user_id=user_id,
            duration_minutes=minutes,
            )
            self.scheduler.wakeup()
            return None

        return self._invalid_command_message()

    # ------------------------------------------------------------------
    # Status / Messaging
    # ------------------------------------------------------------------

    def _build_status_response(self):
        """
        Build SMS-friendly system status text.
        """
        # power_on = self.power_service.is_power_available()
        # signal = self.sim_service.get_signal_strength()
        # sim_ok = self.sim_service.get_sim_status()
        status = self.system_state.snapshot()

        # power_txt = "ON" if power_on else "OFF"
        # signal_txt = f"{signal}%" if sim_ok else "NO SIM"
        
        power_txt = "ON" if status["power_available"] == True else "OFF"
        signal_txt = status["signal_strength"]

        return f"PWR:{power_txt}, SIG:{signal_txt}"

    def _invalid_command_message(self):
        return (
        "Invalid command.\n"
        "Examples:\n"
        "- ON 120\n"
        "- AUTO ON\n"
        "- OFF / STOP\n"
        "- ALL OFF\n"
        "- STATUS"
        )

    def _extract_minutes(self, text):
        match = re.search(r"(\d+)", text)
        return int(match.group(1)) if match else None

    # ------------------------------------------------------------------
    # Event handling (from CommandEventEmitter)
    # ------------------------------------------------------------------

    def handle_event(self, event):
        """
        Receive and react to command lifecycle events.
        """
        etype = event.get("type")
        data = event.get("data", {})
        sender = data.get("sender")

        if not sender:
            # self.logger.info(f"Event received: {etype}")
            return

        dispatch = {
        "PUMP_STARTED": self._on_pump_started,
        "PUMP_COMPLETED": self._on_pump_completed,
        "PUMP_ABORTED_POWER_LOSS": self._on_power_loss,
        "DRY_RUN_WAIT_STARTED": self._on_dry_run_wait,
        "PUMP_ABORTED_MANUAL_STOP": self._on_manual_stop,
        "PUMP_AUTO_STOPPED": self._on_auto_stop,
        "PUMP_CLEARED_ALL": self._on_all_cleared,
        "COMMAND_QUEUED": self._on_command_queued,
        }

        handler = dispatch.get(etype)
        if handler:
            handler(sender, data)
        else:
            self.logger.warning(f"Unhandled event: {etype}")

    # ------------------------------------------------------------------
    # Event handlers (SMS side effects only)
    # ------------------------------------------------------------------

    def _on_pump_started(self, sender, data):
        msg = f"#{data['command_id']} Pump started ({data['mode'].upper()})"
        self.notifier.send(sender, msg)

    def _on_pump_completed(self, sender, data):
        msg = f"#{data['command_id']} Completed in {data['total_runtime_min']} min"
        self.notifier.send(sender, msg)

    def _on_power_loss(self, sender, data):
        self.notifier.send(sender, "Power lost. Waiting to resume.")

    def _on_dry_run_wait(self, sender, data):
        self.notifier.send(sender, "Dry run detected. Waiting for water before resuming.")

    def _on_manual_stop(self, sender, data):
        self.notifier.send(sender, "Pump stopped manually.")

    def _on_auto_stop(self, sender, data):
        self.notifier.send(sender, "AUTO mode stopped.")

    def _on_all_cleared(self, sender, data):
        msg = (
        f"Queue cleared. "
        f"{data.get('deleted_count', 0)} pending removed."
        )
        self.notifier.send(sender, msg)

    def _on_command_queued(self, sender, data):
        msg = f"Command #{data['command_id']} queued."
        self.notifier.send(sender, msg)

    # ------------------------------------------------------------------
    # Authorized SMS delivery
    # ------------------------------------------------------------------
    def process_authorized_sms(self, authorized_sms):
        """Process a delivered list of authorized SMS records.

        SIMService owns discovery, recovery, and redelivery. Each SMS keeps
        the same dictionary shape on Pi and ESP; ``id`` is opaque to this
        controller and is passed back to the service for acknowledgment.
        """
        for sms_dict in authorized_sms:
            sender = sms_dict["sender"]
            message = sms_dict["message"]
            sms_id = sms_dict["id"]
            user_id = sms_dict.get("user_id")
            self.logger.info(f"Processing SMS {sms_id}: {message[:50]}...")

            try:
                # MainController: Parse + Command + Send SMS + Log outgoing
                reply = self.handle_incoming_sms(
                    sender=sender, 
                    text=message, 
                    sms_id=sms_id,
                    user_id = user_id,
                )

            except Exception as e:
                self.logger.exception(
                    "SMS %s command processing failed; it was not accepted",
                    sms_id,
                )
                try:
                    self.sim_service.mark_failed(sms_id, error=str(e))
                except Exception:
                    self.logger.exception(
                        "Could not mark SMS %s as failed", sms_id
                    )
                continue

            # Mark processed only after command creation returns successfully.
            # If this write fails, SIMService keeps the SMS in its pending
            # delivery list and retries it. Command creation is idempotent by
            # sms_id on the Pi implementation.
            try:
                self.sim_service.mark_processed(sms_id)
            except Exception:
                self.logger.exception(
                    "Could not mark SMS %s as processed; it will be retried",
                    sms_id,
                )
                continue

            if reply:
                try:
                    self.sim_service.send_sms(phone=sender, message=reply, rel_sms_id=sms_id)
                except Exception:
                    self.logger.exception("Could not send reply for SMS %s", sms_id)
            self.logger.info("SMS %s processed successfully", sms_id)
                

