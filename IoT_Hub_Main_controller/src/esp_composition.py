"""ESP startup wiring for shared controller services and local adapters."""

from config.config_loader import load_config
from infrastructure.local_command_store import LocalCommandStore
from main_controller import MainController
from services.command_engine import CommandEngine
from services.command_events import CommandEventEmitter
from services.command_scheduler import CommandScheduler
from services.current_monitoring_service import CurrentMonitoringService
from services.null_services.null_current_monitoring_service import (
    NullCurrentMonitoringService,
)
from services.phase_monitor import PhaseMonitor
from services.pump_service import PumpService
from services.saftey_policy_manager import SafetyPolicyManager
from services.sms_notifier import SMSNotifier
from services.system_state import SystemState


class ESPApplication:
    """Small cooperative application facade for the firmware's main loop."""

    def __init__(
        self,
        scheduler,
        sim_service,
        phase_monitor,
        pump_service,
        command_engine,
        system_state,
        sms_poll_interval_sec,
    ):
        self.scheduler = scheduler
        self.sim_service = sim_service
        self.phase_monitor = phase_monitor
        self.pump_service = pump_service
        self.command_engine = command_engine
        self.system_state = system_state
        self.sms_poll_interval_sec = sms_poll_interval_sec
        self._started = False

    def start(self):
        """Start SMS polling after all callbacks and safety checks are ready."""
        if self._started:
            return
        self.sim_service.start_background_polling(
            interval_sec=self.sms_poll_interval_sec
        )
        self.system_state.set_device_status("READY")
        self._started = True

    def poll(self):
        """Poll command work once; call repeatedly from the ESP firmware loop."""
        if not self._started:
            raise RuntimeError("ESP application has not been started")
        return self.scheduler.poll()

    def stop(self):
        """Stop command admission and leave the relay de-energized."""
        self.system_state.set_device_status("STOPPING")
        self.command_engine.request_manual_stop()
        self.sim_service.stop_background_polling()
        self.scheduler.stop()
        self.pump_service.stop()
        self.phase_monitor.stop()
        self.system_state.set_device_status("STOPPED")
        self._started = False


def compose_esp_application(
    pump_gpio,
    power_gpio,
    sim_service,
    current_sensor=None,
    command_store_path="/commands.json",
    config_path="/config/last_known_good_config.json",
    default_duration=0,
    sms_poll_interval_sec=60,
):
    """Build the shared command/safety path using injected ESP hardware.

    ``pump_gpio`` must provide ``on()``, ``off()``, and ``is_on()``. ``power_gpio``
    must provide ``read()`` returning boolean ``green``, ``yellow``, and ``red``
    keys. The SIM service is created by the ESP SMS plugin and modem setup is
    completed by the board entry point before this function is called.
    """
    system_state = SystemState()
    system_state.set_device_status("STARTING")

    # De-energize first. No config, queue, SMS, or power read may start the pump.
    pump_gpio.off()
    system_state.set_pump_state(False)

    config = load_config(None, cache_path=config_path)
    system_state.set_configuration_status(
        "VALID",
        source=config.configuration_source,
    )

    event_emitter = CommandEventEmitter()
    safety_policy = SafetyPolicyManager(
        safety_lock_repo=None,
        event_emitter=event_emitter,
        config=config,
        system_state=system_state,
    )

    # Read live power before constructing a scheduler that can resume commands.
    power_monitor = PhaseMonitor(
        gpio_reader=power_gpio,
        repository=None,
        event_emitter=event_emitter,
        saftey_policy_manager=safety_policy,
        system_state=system_state,
        cooperative=True,
    )

    command_store = LocalCommandStore(path=command_store_path)
    pump_service = PumpService(
        gpio=pump_gpio,
        repository=None,
        pump_id=None,
        system_state=system_state,
    )

    if config.current_monitor_enabled and current_sensor is not None:
        current_monitor = CurrentMonitoringService(
            sensor=current_sensor,
            current_repo=None,
            saftey_policy_manager=safety_policy,
            event_emitter=event_emitter,
            config=config,
            system_state=system_state,
        )
        system_state.set_current_monitor_status("IDLE")
    else:
        current_monitor = NullCurrentMonitoringService()
        system_state.set_current_monitor_status("DISABLED")

    command_engine = CommandEngine(
        pump_service=pump_service,
        current_monitor=current_monitor,
        command_store=command_store,
        saftey_policy_manager=safety_policy,
        system_state=system_state,
        event_emitter=event_emitter,
        power_monitor=power_monitor,
    )
    scheduler = CommandScheduler(
        engine=command_engine,
        command_store=command_store,
        saftey_policy_manager=safety_policy,
        poll_interval=1,
        power_monitor=power_monitor,
    )
    notifier = SMSNotifier(sim_service)
    main_controller = MainController(
        scheduler=scheduler,
        command_engine=command_engine,
        power_service=power_monitor,
        sim_service=sim_service,
        notifier=notifier,
        system_state=system_state,
        default_duration=default_duration,
    )

    event_emitter.register(system_state.handle_event)
    event_emitter.register(main_controller.handle_event)

    return ESPApplication(
        scheduler=scheduler,
        sim_service=sim_service,
        phase_monitor=power_monitor,
        pump_service=pump_service,
        command_engine=command_engine,
        system_state=system_state,
        sms_poll_interval_sec=sms_poll_interval_sec,
    )
