from services.notifier import Notifier

class SMSNotifier(Notifier):
    def __init__(self, sms_handler):
        self.sms_handler = sms_handler

    def send(self, recipient, message, meta=None):
        return self.sms_handler.send_sms(recipient, message)
