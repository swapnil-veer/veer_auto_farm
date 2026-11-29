# composition.py
from dotenv import load_dotenv
import os
import threading
from logging_config import logger
load_dotenv()

# Infrastructure
from infrastructure.gpio_seed import (
    GPIO_PINS,
    setup_gpio_runtime,
    setup_gpio_safe_defaults,
)
from infrastructure.command_repository import CommandRepository
from infrastructure.local_command_store import LocalCommandStore
from infrastructure.pump_repository import PumpRepository
from infrastructure.sms_repository import SMSRepository
from infrastructure.phase_repository import PhaseRepository
from infrastructure.user_repository import UserRepository
from infrastructure.current_reading_repository import CurrentReadingRepository
from infrastructure.saftey_lock_repository import SafetyLockRepository
from infrastructure.module_configuration_repository import ModuleConfigurationRepository

# Hardware
APP_MODE = os.getenv("APP_MODE", "prod")

from hardware.hardware_provider import HardwareProvider

# provider = HardwareProvider(APP_MODE)

# gpio = provider.get_gpio()
# SIMModem = provider.get_sim
# PumpGPIO = provider.get_pump_gpio
# PhaseGPIO = provider.get_phase_gpio
# CurrentSensor = provider.get_current_sensor
# LCDDriver = provider.get_lcd


# Services

from services.pump_service import PumpService
from services.pump_context import PumpContextManager
from services.phase_monitor import PhaseMonitor
from services.sim_service import SIMService
from services.sms_notifier import SMSNotifier
from services.command_engine import CommandEngine
from services.command_scheduler import CommandScheduler
from services.command_events import CommandEventEmitter
from services.logging_handler import EventLoggingHandler
from services.lcd_service import LCDService
from services.current_monitoring_service import CurrentMonitoringService
from services.saftey_policy_manager import SafetyPolicyManager
from services.system_state import SystemState
from services.module_configuration_service import ModuleConfigurationService
from config.config_loader import (
    ConfigurationUnavailableError,
    load_config,
)

# Null services
from services.null_services.null_current_monitoring_service import NullCurrentMonitoringService
from services.null_services.null_lcd_service import NullLCDService

# Controller
from main_controller import MainController

class ApplicationContext:
    """
    Holds references to all long-lived services.
    Useful for startup, shutdown, and diagnostics.
    """
    def __init__(self, app, 
                 module_configuration_service,
                 scheduler, sim_service, phase_monitor, system_state, pump_service, 
                 phase_gpio, sim_modem, lcd_driver, current_sensor,
                 sms_repo,
                 ):
        self.app = app
        self.module_configuration_service = module_configuration_service
        self.scheduler = scheduler
        self.sim_service = sim_service
        self.phase_monitor = phase_monitor
        self.system_state = system_state
        self.pump_service = pump_service
        self.phase_gpio = phase_gpio 
        self.sim_modem = sim_modem
        self.lcd_driver  = lcd_driver 
        self.current_sensor = current_sensor

        self.sms_repo = sms_repo

def _build_command_store(app):
    """Select command persistence; SQLite remains the default on Raspberry Pi."""
    backend = os.getenv("COMMAND_STORE_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite":
        return CommandRepository(app)
    if backend == "local":
        path = os.getenv("LOCAL_COMMAND_STORE_PATH", "commands.json")
        logger.info("Using file-backed command store at %s", path)
        return LocalCommandStore(path=path)
    raise ValueError(
        "Unsupported COMMAND_STORE_BACKEND {!r}; expected 'sqlite' or 'local'".format(
            backend
        )
    )

def compose_application(app):
    """
    Composition root:
    - Build object graph
    - Wire dependencies
    - Start background services
    """

    logger.info("Composing application services...")
    system_state = SystemState()
    system_state.set_device_status("STARTING")
    app.extensions["system_state"] = system_state

    # Initiate the hardware provider
    provider = HardwareProvider(os.getenv("APP_MODE", "prod"))

    gpio = provider.get_gpio()
    setup_gpio_safe_defaults(gpio)

    # -------------------------
    # Repositories (DB)
    # -------------------------
    module_configuration_repo = ModuleConfigurationRepository(app)
    command_store = _build_command_store(app)
    pump_repo = PumpRepository(app)
    sms_repo = SMSRepository(app)
    phase_repo = PhaseRepository(app)
    user_repo = UserRepository(app)
    current_repo = CurrentReadingRepository(app)
    saftey_lock_repo = SafetyLockRepository(app)

    module_configuration_service = ModuleConfigurationService(module_configuration_repo)
    try:
        config = load_config(module_configuration_service)
    except ConfigurationUnavailableError:
        logger.critical(
            "No valid configuration source; remaining in CONFIG_ERROR_SAFE"
        )
        system_state.set_configuration_status("INVALID")
        system_state.set_device_status("CONFIG_ERROR_SAFE")
        return ApplicationContext(
            app=app,
            module_configuration_service=module_configuration_service,
            scheduler=None,
            sim_service=None,
            phase_monitor=None,
            system_state=system_state,
            pump_service=None,
            phase_gpio=None,
            sim_modem=None,
            lcd_driver=None,
            current_sensor=None,
            sms_repo=sms_repo,
        )

    system_state.set_configuration_status(
        "VALID", source=config.configuration_source
    )
    system_state.set_current_monitor_status(
        "IDLE" if config.current_monitor_enabled else "DISABLED"
    )

    setup_gpio_runtime(app, gpio, safe_initialized=True)

    # Use the startup configuration snapshot for hardware and services.
    lcd_enabled = config.lcd_enabled
    current_monitor_enabled = config.current_monitor_enabled

    # -------------------------
    # Hardware adapters
    # -------------------------
    

    try:
        pump_id = pump_repo.get_default_pump_id()
        pump_pin = pump_repo.get_pump_gpio_pin(pump_id)
    except Exception:
        logger.exception(
            "Pump GPIO configuration unavailable; using board default relay"
        )
        pump_id = None
        pump_pin = GPIO_PINS["relay_pi_onoff"]["gpio_pin"]

    pump_gpio = provider.get_pump_gpio(gpio, pump_pin)
    phase_gpio = provider.get_phase_gpio()
    sim_modem = provider.get_sim()

    if current_monitor_enabled:
        current_sensor = provider.get_current_sensor()
    else:
        current_sensor = provider.get_current_sensor()


    if lcd_enabled:
        lcd_driver = provider.get_lcd(config.lcd_i2c_address)
    else:
        lcd_driver = None


    # emmitter
    event_emitter = CommandEventEmitter()

    # -------------------------
    # Core services
    # -------------------------
    event_logger = EventLoggingHandler()

    saftey_policy = SafetyPolicyManager(
        safety_lock_repo=saftey_lock_repo,
        event_emitter=event_emitter,
        config=config,
        system_state=system_state,
    )

    pump_service = PumpService(
        pump_gpio, pump_repo, pump_id, system_state=system_state
    )
    # pump_context = PumpContextManager(pump_service)


    phase_monitor = PhaseMonitor(
        gpio_reader=phase_gpio,
        repository=phase_repo,
        saftey_policy_manager = saftey_policy,
        system_state=system_state,
        event_emitter = event_emitter,
        poll_interval=1,
    )
    # -------------------------
    # Power abstraction
    # -------------------------
    power_service = phase_monitor # conforms to is_power_available()

    sim_service = SIMService(
        modem=sim_modem,
        user_repo=user_repo,
        sms_repo=sms_repo,
        event_emitter=event_emitter,
        system_state=system_state,
        poll_interval=60,
    )

    sms_notifier = SMSNotifier(sim_service)
  


    # -------------------------
    # Voluntary Services
    # -------------------------
    if current_monitor_enabled:
        current_monitor = CurrentMonitoringService(
            sensor = current_sensor,
            current_repo = current_repo,
            saftey_policy_manager = saftey_policy,
            event_emitter = event_emitter,
            config=config,
            system_state=system_state,
        )
    else:
        current_monitor = NullCurrentMonitoringService()




    # -------------------------
    # Command orchestration
    # -------------------------
    command_engine = CommandEngine(
        # pump_context_manager=pump_context,
        pump_service = pump_service,
        current_monitor=current_monitor,
        command_store=command_store,
        saftey_policy_manager = saftey_policy,
        system_state = system_state,
        event_emitter=event_emitter,
        power_monitor=phase_monitor,
    )

    scheduler = CommandScheduler(
        engine=command_engine,
        command_store=command_store,
        saftey_policy_manager=saftey_policy,
        poll_interval=60,
        power_monitor=phase_monitor,
    )

    # -------------------------
    # Voluntary Services
    # -------------------------
    if lcd_enabled:
        lcd_service = LCDService(
            lcd_driver=lcd_driver,
            system_state=system_state,
            poll_interval=config.lcd_refresh_interval_sec,
            config=config,
        )
    else:
        lcd_service = NullLCDService()

    event_emitter.register(system_state.handle_event)
    event_emitter.register(event_logger.handle_event)
    event_emitter.register(lcd_service.handle_event)

    # -------------------------
    # Main controller
    # -------------------------
    main_controller = MainController(
        scheduler=scheduler,
        command_engine=command_engine,
        power_service=power_service,
        sim_service=sim_service,
        notifier=sms_notifier,
        system_state=system_state,
    )

    # event_emitter.register(system_state.handle_event)
    event_emitter.register(main_controller.handle_event)

    system_state.set_device_status("READY")

    # -------------------------
    # Start background workers after shared state and event handlers are ready
    # -------------------------
    lcd_service.start()
    power_service.start()
    sim_service.start()
    scheduler.start()

    logger.info("Application composition complete.")

    return ApplicationContext(
        app=app,
        module_configuration_service=module_configuration_service,
        scheduler=scheduler,
        sim_service=sim_service,
        phase_monitor=phase_monitor,
        system_state=system_state,
        pump_service = pump_service, 
        phase_gpio = phase_gpio, 
        sim_modem = sim_modem, 
        lcd_driver  = lcd_driver, 
        current_sensor = current_sensor,

        sms_repo=sms_repo,
        )
