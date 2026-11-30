class Notifier:
    """
    Abstract notification interface.
    """

    def send(self, recipient, message, meta=None):
        raise NotImplementedError


class SMSNotifier(Notifier):
    """Forward notification requests through the configured SMS service."""

    def __init__(self, sms_handler):
        self.sms_handler = sms_handler

    def send(self, recipient, message, meta=None):
        return self.sms_handler.send_sms(recipient, message)
