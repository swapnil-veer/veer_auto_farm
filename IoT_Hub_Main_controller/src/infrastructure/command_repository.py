from app import db
from database.models.command import Command
from domain.commands import CommandStatus, CommandType
from services.command_store import CommandStore
from threading import RLock


class CommandRepository(CommandStore):
    # This Pi controller has one database process. Serialize admission so a
    # retried SMS is looked up before another command row can be inserted.
    _create_lock = RLock()

    def __init__(self, app):
        self.app = app

    def create(self, **fields):
        sms_id = fields.get("sms_id")
        with self._create_lock, self.app.app_context():
            if sms_id is not None:
                existing = Command.query.filter_by(sms_id=sms_id).first()
                if existing:
                    return existing._to_dict()

            cmd = Command(**fields)
            db.session.add(cmd)
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()

                # A connection can fail after the database committed. Check
                # whether this SMS already has a command before propagating.
                if sms_id is not None:
                    try:
                        existing = Command.query.filter_by(
                            sms_id=sms_id
                        ).first()
                    except Exception:
                        existing = None
                    if existing:
                        return existing._to_dict()
                raise
            return cmd._to_dict()

    def get(self, cmd_id):
        with self.app.app_context():
            cmd = Command.query.get(cmd_id)
            return cmd._to_dict() if cmd else None

    def update(self, cmd_id: int, **updates):
        with self.app.app_context():
            Command.query.filter_by(id=cmd_id).update(updates)
            db.session.commit()

    @staticmethod
    def _exclude_local_terminal(query, exclude_ids):
        if exclude_ids:
            query = query.filter(~Command.id.in_(exclude_ids))
        return query

    def get_active_command(self, exclude_ids=()):
        with self.app.app_context():
            query = Command.query.filter_by(status=CommandStatus.RUNNING)
            cmd = self._exclude_local_terminal(query, exclude_ids).first()
            if cmd:
                return cmd._to_dict()

    def get_next_queued(self, exclude_ids=()):
        with self.app.app_context():
            query = Command.query.filter_by(status=CommandStatus.QUEUED)
            cmd = (self._exclude_local_terminal(query, exclude_ids)
            .order_by(Command.priority, Command.created_at)
            .first()
            )
            if cmd:
                return cmd._to_dict()

    def get_waiting_for_power(self, exclude_ids=()):
        with self.app.app_context():
            query = Command.query.filter_by(status=CommandStatus.WAITING_FOR_POWER)
            cmd = (
            self._exclude_local_terminal(query, exclude_ids)
            .order_by(Command.priority, Command.created_at)
            .first()
            )
            if cmd:
                return cmd._to_dict()
            
    def get_waiting_for_water(self, exclude_ids=()):
        with self.app.app_context():
            query = Command.query.filter_by(status=CommandStatus.WAITING_FOR_WATER)
            cmd = (
            self._exclude_local_terminal(query, exclude_ids)
            .order_by(Command.priority, Command.created_at)
            .first()
            )
            if cmd:
                return cmd._to_dict()

    def delete(self, cmd_id: int, ):
        with self.app.app_context():
            cmd = Command.query.get(cmd_id)

            if not cmd:
                return False

            db.session.delete(cmd)
            db.session.commit()
