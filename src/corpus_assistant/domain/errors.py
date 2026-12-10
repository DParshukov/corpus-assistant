class DocumentError(ValueError):
    pass


class ModelUnavailable(RuntimeError):
    pass


class RecordNotFound(LookupError):
    pass


class RecognitionUnavailable(RuntimeError):
    pass
