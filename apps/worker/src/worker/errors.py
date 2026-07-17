class JobCancelledError(Exception):
    """Raised when a job has cancel_requested set."""


class LeaseLostError(Exception):
    """Raised when the worker no longer holds the job lease."""


LostLeaseError = LeaseLostError
