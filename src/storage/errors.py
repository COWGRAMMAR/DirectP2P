class StorageError(Exception):
    pass


class StorageValidationError(StorageError):
    pass


class StorageNotFoundError(StorageError):
    pass


class StorageConflictError(StorageError):
    pass


class StorageConsistencyError(StorageError):
    pass


class StorageTransactionError(StorageError):
    pass
