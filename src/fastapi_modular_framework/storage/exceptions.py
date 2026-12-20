"""Storage exceptions. Messages are fixed, safe strings: they never contain credentials,
absolute filesystem paths, bucket/endpoint details or file contents. Original errors are chained."""

from fastapi_modular_framework.framework.exceptions import AppException


class StorageException(AppException):
    status_code = 500
    error_code = "STORAGE_ERROR"
    default_message = "A storage error occurred."


class StorageDisabledError(StorageException):
    error_code = "STORAGE_DISABLED"
    default_message = "Storage is disabled (set STORAGE_ENABLED=true)."


class StorageConfigurationError(StorageException):
    error_code = "STORAGE_CONFIGURATION_ERROR"
    default_message = "Storage configuration is invalid."


class StorageDependencyError(StorageConfigurationError):
    """An optional package (boto3) is not installed."""

    error_code = "STORAGE_DEPENDENCY_MISSING"
    default_message = "A required optional package is not installed."


class UnknownDiskError(StorageException):
    status_code = 404
    error_code = "STORAGE_UNKNOWN_DISK"
    default_message = "The storage disk is not configured."


class DuplicateDiskError(StorageConfigurationError):
    error_code = "STORAGE_DUPLICATE_DISK"
    default_message = "A disk with this name is already registered."


class InvalidPathError(StorageException, ValueError):
    status_code = 400
    error_code = "STORAGE_INVALID_PATH"
    default_message = "The storage path is not valid."


class StorageFileNotFoundError(StorageException):
    status_code = 404
    error_code = "STORAGE_FILE_NOT_FOUND"
    default_message = "The file does not exist."


class FileAlreadyExistsError(StorageException):
    status_code = 409
    error_code = "STORAGE_FILE_EXISTS"
    default_message = "The file already exists (pass overwrite=True to replace it)."


class PrivateFileError(StorageException):
    status_code = 403
    error_code = "STORAGE_PRIVATE_FILE"
    default_message = "This disk is private: it has no public URLs. Use temporary_url() or an application endpoint."


class FileTooLargeError(StorageException):
    status_code = 413
    error_code = "STORAGE_FILE_TOO_LARGE"
    default_message = "The file is larger than the allowed size."


class FileValidationError(StorageException, ValueError):
    status_code = 422
    error_code = "STORAGE_FILE_INVALID"
    default_message = "The file is not allowed."


class SignedUrlError(StorageException):
    status_code = 403
    error_code = "STORAGE_SIGNED_URL_INVALID"
    default_message = "The link is invalid or has expired."


class StorageIOError(StorageException):
    """A filesystem or provider failure (details are logged without sensitive data, never returned)."""

    status_code = 502
    error_code = "STORAGE_IO_ERROR"
    default_message = "The storage operation failed."
