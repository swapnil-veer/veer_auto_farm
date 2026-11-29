class Notifier:
    """
    Abstract notification interface.
    """

    def send(self, recipient, message, meta=None):
        raise NotImplementedError
