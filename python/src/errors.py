class MailError(Exception):
    def __init__(self, message, *, code=None, write_uncertain=False, retryable=False):
        super().__init__(message)
        self.code = code or ("OWA_SESSION_EXPIRED" if message == "OWA_SESSION_EXPIRED" else "MAIL_ERROR")
        self.write_uncertain = write_uncertain
        self.retryable = retryable
