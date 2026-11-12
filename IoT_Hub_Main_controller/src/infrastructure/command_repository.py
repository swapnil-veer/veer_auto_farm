from app import db
from database.models.command import Command, CommandStatus, CommandType

class CommandRepository:
    def __init__(self, app):
        self.app = app

    def create(self, **fields) -> Command:
        with self.app.app_context():
            cmd = Command(**fields)
            db.session.add(cmd)
            db.session.commit()
            return cmd

    def get(self, cmd_id: int) -> Command | None:
            with self.app.app_context():
                cmd = Command.query.get(cmd_id)
                return cmd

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
