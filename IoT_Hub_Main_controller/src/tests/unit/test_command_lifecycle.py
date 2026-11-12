from datetime import datetime
from types import SimpleNamespace

from database.models.command import CommandStatus, CommandType
from services.command_engine import CommandEngine, ExecutionResult


class FakeCommandRepository:
    def __init__(self, failures=0):
        self.failures = failures
        self.updates = []
        self.excluded_ids = None

    def update(self, command_id, **updates):
        if self.failures:
            self.failures -= 1
            raise RuntimeError("database unavailable")
        self.updates.append((command_id, updates))

    def get_next_queued(self, exclude_ids=()):
        self.excluded_ids = tuple(exclude_ids)
        return None


class FakeSystemState:
    def clear_current_command(self):
        pass

    def clear_next_command(self):
        pass


class FakeEventEmitter:
    def __init__(self):
        self.events = []

    def emit(self, event_type, data=None):
        self.events.append((event_type, data or {}))


def make_engine(repo):
    return CommandEngine(
        pump_service=None,
        current_monitor=None,
        command_repo=repo,
        saftey_policy_manager=None,
        system_state=FakeSystemState(),
        event_emitter=FakeEventEmitter(),
    )


def make_command():
    return SimpleNamespace(
        id=17,
        ctype=CommandType.MANUAL_ON,
        sender_phone="+10000000000",
        runtime_sec=0,
        target_duration_sec=600,
    )


def test_dry_run_saves_waiting_for_water_and_emits_event():
    repo = FakeCommandRepository()
    engine = make_engine(repo)

    engine._handle_result(
        make_command(),
        ExecutionResult.DRY_RUN,
        runtime=90,
    )

    assert repo.updates == [
        (
            17,
            {
                "status": CommandStatus.WAITING_FOR_WATER,
                "runtime_sec": 90,
            },
        )
    ]
    assert engine.event_emitter.events[0][0] == "DRY_RUN_WAIT_STARTED"
    assert not engine.is_locally_terminal(17)


def test_failed_running_write_is_merged_with_final_status_retry():
    repo = FakeCommandRepository(failures=1)
    engine = make_engine(repo)

    assert not engine._persist_update(17, status=CommandStatus.RUNNING)
    assert engine._persist_update(
        17,
        status=CommandStatus.COMPLETED,
        completed_at=datetime.utcnow(),
        runtime_sec=42,
    )

    persisted = repo.updates[-1][1]
    assert persisted["status"] == CommandStatus.COMPLETED
    assert persisted["runtime_sec"] == 42
    assert "completed_at" in persisted


def test_completed_command_is_locally_excluded_from_next_queue_display():
    repo = FakeCommandRepository()
    engine = make_engine(repo)

    engine._handle_result(make_command(), ExecutionResult.COMPLETED, runtime=600)

    assert repo.excluded_ids == (17,)
    assert engine.is_locally_terminal(17)
