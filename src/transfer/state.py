from enum import Enum


class StateTransitionError(ValueError):
    pass


class SessionState(str, Enum):
    AwaitingApproval = "AwaitingApproval"
    Transferring = "Transferring"
    Paused = "Paused"
    Interrupted = "Interrupted"
    Failed = "Failed"
    Completed = "Completed"
    Cancelled = "Cancelled"
    Rejected = "Rejected"


class FileState(str, Enum):
    Pending = "Pending"
    Transferring = "Transferring"
    Paused = "Paused"
    Interrupted = "Interrupted"
    Verifying = "Verifying"
    Completed = "Completed"
    Failed = "Failed"
    Cancelled = "Cancelled"
    Skipped = "Skipped"


class SessionEvent(str, Enum):
    Accept = "Accept"
    Reject = "Reject"
    Cancel = "Cancel"
    Pause = "Pause"
    Interrupt = "Interrupt"
    FileFailed = "FileFailed"
    QueueComplete = "QueueComplete"
    Resume = "Resume"
    ResumeUnavailable = "ResumeUnavailable"
    Retry = "Retry"
    Skip = "Skip"


class FileEvent(str, Enum):
    Start = "Start"
    Skip = "Skip"
    Cancel = "Cancel"
    Pause = "Pause"
    Interrupt = "Interrupt"
    AllBytesReceived = "AllBytesReceived"
    FileError = "FileError"
    Resume = "Resume"
    ResumeUnavailable = "ResumeUnavailable"
    SourceInvalid = "SourceInvalid"
    VerifySuccess = "VerifySuccess"
    VerifyFailed = "VerifyFailed"
    Retry = "Retry"


def _require(*names):
    return lambda conditions: all(conditions.get(name) for name in names)


def _retry(conditions):
    ready = all(
        conditions.get(name)
        for name in ("source_valid", "checkpoint_valid", "resume_negotiated")
    )
    # A SHA-256 mismatch leaves no trustworthy partial data to resume from.
    return ready and (
        not conditions.get("sha256_mismatch") or conditions.get("offset") == 0
    )


_SESSION_TRANSITIONS = {
    (SessionState.AwaitingApproval, SessionEvent.Accept): (
        SessionState.Transferring,
        None,
    ),
    (SessionState.AwaitingApproval, SessionEvent.Reject): (SessionState.Rejected, None),
    (SessionState.AwaitingApproval, SessionEvent.Cancel): (
        SessionState.Cancelled,
        None,
    ),
    (SessionState.Transferring, SessionEvent.Pause): (SessionState.Paused, None),
    (SessionState.Transferring, SessionEvent.Interrupt): (
        SessionState.Interrupted,
        None,
    ),
    (SessionState.Transferring, SessionEvent.FileFailed): (SessionState.Failed, None),
    (SessionState.Transferring, SessionEvent.QueueComplete): (
        SessionState.Completed,
        None,
    ),
    (SessionState.Transferring, SessionEvent.Cancel): (SessionState.Cancelled, None),
    (SessionState.Paused, SessionEvent.Resume): (
        SessionState.Transferring,
        _require("resume_negotiated"),
    ),
    (SessionState.Paused, SessionEvent.Interrupt): (SessionState.Interrupted, None),
    (SessionState.Paused, SessionEvent.Cancel): (SessionState.Cancelled, None),
    (SessionState.Interrupted, SessionEvent.Resume): (
        SessionState.Transferring,
        _require("peer_available", "resume_negotiated"),
    ),
    (SessionState.Interrupted, SessionEvent.ResumeUnavailable): (
        SessionState.Interrupted,
        None,
    ),
    (SessionState.Interrupted, SessionEvent.Cancel): (SessionState.Cancelled, None),
    (SessionState.Failed, SessionEvent.Retry): (SessionState.Transferring, None),
    (SessionState.Failed, SessionEvent.Skip): (SessionState.Transferring, None),
    (SessionState.Failed, SessionEvent.Cancel): (SessionState.Cancelled, None),
}


_FILE_TRANSITIONS = {
    (FileState.Pending, FileEvent.Start): (
        FileState.Transferring,
        _require("session_active", "source_valid"),
    ),
    (FileState.Pending, FileEvent.Skip): (FileState.Skipped, None),
    (FileState.Pending, FileEvent.Cancel): (FileState.Cancelled, None),
    (FileState.Transferring, FileEvent.Pause): (
        FileState.Paused,
        _require("chunk_finished", "pause_confirmed"),
    ),
    (FileState.Transferring, FileEvent.Interrupt): (FileState.Interrupted, None),
    (FileState.Transferring, FileEvent.AllBytesReceived): (FileState.Verifying, None),
    (FileState.Transferring, FileEvent.FileError): (FileState.Failed, None),
    (FileState.Transferring, FileEvent.Cancel): (FileState.Cancelled, None),
    (FileState.Paused, FileEvent.Resume): (
        FileState.Transferring,
        _require("resume_negotiated"),
    ),
    (FileState.Paused, FileEvent.Interrupt): (FileState.Interrupted, None),
    (FileState.Paused, FileEvent.Cancel): (FileState.Cancelled, None),
    (FileState.Interrupted, FileEvent.Resume): (
        FileState.Transferring,
        _require("peer_available", "source_valid", "offset_agreed"),
    ),
    (FileState.Interrupted, FileEvent.ResumeUnavailable): (FileState.Interrupted, None),
    (FileState.Interrupted, FileEvent.SourceInvalid): (FileState.Failed, None),
    (FileState.Interrupted, FileEvent.Cancel): (FileState.Cancelled, None),
    (FileState.Verifying, FileEvent.VerifySuccess): (FileState.Completed, None),
    (FileState.Verifying, FileEvent.VerifyFailed): (FileState.Failed, None),
    (FileState.Verifying, FileEvent.Cancel): (FileState.Cancelled, None),
    (FileState.Failed, FileEvent.Retry): (FileState.Transferring, _retry),
    (FileState.Failed, FileEvent.Skip): (FileState.Skipped, None),
    (FileState.Failed, FileEvent.Cancel): (FileState.Cancelled, None),
}


def _transition(table, state, event, conditions):
    try:
        next_state, guard = table[(state, event)]
    except KeyError:
        raise StateTransitionError(
            "illegal transition: {} + {}".format(state, event)
        ) from None
    if guard is not None and not guard(conditions):
        raise StateTransitionError("guard rejected: {} + {}".format(state, event))
    return next_state


def session_transition(state, event, **conditions):
    if not isinstance(state, SessionState) or not isinstance(event, SessionEvent):
        raise StateTransitionError("unknown session state or event")
    return _transition(_SESSION_TRANSITIONS, state, event, conditions)


def file_transition(state, event, **conditions):
    if not isinstance(state, FileState) or not isinstance(event, FileEvent):
        raise StateTransitionError("unknown file state or event")
    return _transition(_FILE_TRANSITIONS, state, event, conditions)
