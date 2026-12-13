import unittest

from src.transfer.state import (
    FileEvent,
    FileState,
    SessionEvent,
    SessionState,
    StateTransitionError,
    file_transition,
    file_transition_allowed,
    session_transition,
    session_transition_allowed,
)


def conditions(**overrides):
    values = {
        "session_active": True,
        "source_valid": True,
        "checkpoint_valid": True,
        "resume_negotiated": True,
        "peer_available": True,
        "offset_agreed": True,
        "chunk_finished": True,
        "pause_confirmed": True,
        "sha256_mismatch": False,
        "offset": 0,
    }
    values.update(overrides)
    return values


class StateModelTests(unittest.TestCase):
    def test_enum_members(self):
        self.assertEqual(len(SessionState), 8)
        self.assertEqual(
            {member.name for member in SessionState},
            {
                "AwaitingApproval",
                "Transferring",
                "Paused",
                "Interrupted",
                "Failed",
                "Completed",
                "Cancelled",
                "Rejected",
            },
        )
        self.assertEqual(len(FileState), 9)
        self.assertEqual(
            {member.name for member in FileState},
            {
                "Pending",
                "Transferring",
                "Paused",
                "Interrupted",
                "Verifying",
                "Completed",
                "Failed",
                "Cancelled",
                "Skipped",
            },
        )
        self.assertFalse(hasattr(SessionState, "PartiallyCompleted"))
        self.assertFalse(hasattr(FileState, "PartiallyCompleted"))
        self.assertEqual(
            {member.name for member in SessionEvent},
            {
                "Accept",
                "Reject",
                "Cancel",
                "Pause",
                "Interrupt",
                "FileFailed",
                "QueueComplete",
                "Resume",
                "ResumeUnavailable",
                "Retry",
                "Skip",
            },
        )
        self.assertEqual(
            {member.name for member in FileEvent},
            {
                "Start",
                "Skip",
                "Cancel",
                "Pause",
                "Interrupt",
                "AllBytesReceived",
                "FileError",
                "Resume",
                "ResumeUnavailable",
                "SourceInvalid",
                "VerifySuccess",
                "VerifyFailed",
                "Retry",
            },
        )

    def test_valid_session_transitions(self):
        cases = [
            (
                SessionState.AwaitingApproval,
                SessionEvent.Accept,
                SessionState.Transferring,
            ),
            (SessionState.AwaitingApproval, SessionEvent.Reject, SessionState.Rejected),
            (
                SessionState.AwaitingApproval,
                SessionEvent.Cancel,
                SessionState.Cancelled,
            ),
            (
                SessionState.AwaitingApproval,
                SessionEvent.Interrupt,
                SessionState.Interrupted,
            ),
            (
                SessionState.AwaitingApproval,
                SessionEvent.FileFailed,
                SessionState.Failed,
            ),
            (SessionState.Transferring, SessionEvent.Pause, SessionState.Paused),
            (
                SessionState.Transferring,
                SessionEvent.Interrupt,
                SessionState.Interrupted,
            ),
            (SessionState.Transferring, SessionEvent.FileFailed, SessionState.Failed),
            (
                SessionState.Transferring,
                SessionEvent.QueueComplete,
                SessionState.Completed,
            ),
            (SessionState.Transferring, SessionEvent.Cancel, SessionState.Cancelled),
            (SessionState.Paused, SessionEvent.Resume, SessionState.Transferring),
            (SessionState.Paused, SessionEvent.Interrupt, SessionState.Interrupted),
            (SessionState.Paused, SessionEvent.Cancel, SessionState.Cancelled),
            (SessionState.Interrupted, SessionEvent.Resume, SessionState.Transferring),
            (
                SessionState.Interrupted,
                SessionEvent.ResumeUnavailable,
                SessionState.Interrupted,
            ),
            (SessionState.Interrupted, SessionEvent.Cancel, SessionState.Cancelled),
            (SessionState.Failed, SessionEvent.Retry, SessionState.Transferring),
            (SessionState.Failed, SessionEvent.Skip, SessionState.Transferring),
            (SessionState.Failed, SessionEvent.Cancel, SessionState.Cancelled),
        ]
        for state, event, expected in cases:
            with self.subTest(state=state, event=event):
                self.assertEqual(
                    session_transition(state, event, **conditions()), expected
                )

    def test_valid_file_transitions(self):
        cases = [
            (FileState.Pending, FileEvent.Start, FileState.Transferring),
            (FileState.Pending, FileEvent.Skip, FileState.Skipped),
            (FileState.Pending, FileEvent.Cancel, FileState.Cancelled),
            (FileState.Pending, FileEvent.Interrupt, FileState.Interrupted),
            (FileState.Transferring, FileEvent.Pause, FileState.Paused),
            (FileState.Transferring, FileEvent.Interrupt, FileState.Interrupted),
            (FileState.Transferring, FileEvent.AllBytesReceived, FileState.Verifying),
            (FileState.Transferring, FileEvent.FileError, FileState.Failed),
            (FileState.Transferring, FileEvent.Cancel, FileState.Cancelled),
            (FileState.Paused, FileEvent.Resume, FileState.Transferring),
            (FileState.Paused, FileEvent.Interrupt, FileState.Interrupted),
            (FileState.Paused, FileEvent.Cancel, FileState.Cancelled),
            (FileState.Interrupted, FileEvent.Resume, FileState.Transferring),
            (FileState.Interrupted, FileEvent.ResumeUnavailable, FileState.Interrupted),
            (FileState.Interrupted, FileEvent.SourceInvalid, FileState.Failed),
            (FileState.Interrupted, FileEvent.Cancel, FileState.Cancelled),
            (FileState.Verifying, FileEvent.VerifySuccess, FileState.Completed),
            (FileState.Verifying, FileEvent.VerifyFailed, FileState.Failed),
            (FileState.Verifying, FileEvent.Cancel, FileState.Cancelled),
            (FileState.Failed, FileEvent.Retry, FileState.Transferring),
            (FileState.Failed, FileEvent.Skip, FileState.Skipped),
            (FileState.Failed, FileEvent.Cancel, FileState.Cancelled),
        ]
        for state, event, expected in cases:
            with self.subTest(state=state, event=event):
                self.assertEqual(
                    file_transition(state, event, **conditions()), expected
                )

    def test_illegal_session_transitions(self):
        cases = [
            (SessionState.AwaitingApproval, SessionEvent.Pause),
            (SessionState.Transferring, SessionEvent.Accept),
            (SessionState.Paused, SessionEvent.QueueComplete),
            (SessionState.Interrupted, SessionEvent.FileFailed),
            (SessionState.Failed, SessionEvent.Resume),
        ]
        for state, event in cases:
            with self.subTest(state=state, event=event):
                with self.assertRaises(StateTransitionError):
                    session_transition(state, event, **conditions())

    def test_illegal_file_transitions(self):
        cases = [
            (FileState.Pending, FileEvent.FileError),
            (FileState.Transferring, FileEvent.Start),
            (FileState.Paused, FileEvent.VerifySuccess),
            (FileState.Interrupted, FileEvent.FileError),
            (FileState.Verifying, FileEvent.Start),
            (FileState.Failed, FileEvent.VerifySuccess),
        ]
        for state, event in cases:
            with self.subTest(state=state, event=event):
                with self.assertRaises(StateTransitionError):
                    file_transition(state, event, **conditions())

    def test_failed_guard_keeps_session_state(self):
        state = SessionState.Paused
        with self.assertRaises(StateTransitionError):
            session_transition(state, SessionEvent.Resume, resume_negotiated=False)
        self.assertEqual(state, SessionState.Paused)

    def test_failed_guard_keeps_file_state(self):
        state = FileState.Transferring
        with self.assertRaises(StateTransitionError):
            file_transition(state, FileEvent.Pause, chunk_finished=False)
        self.assertEqual(state, FileState.Transferring)

    def test_session_guards(self):
        cases = [
            (SessionState.Paused, SessionEvent.Resume, {"resume_negotiated": False}),
            (SessionState.Interrupted, SessionEvent.Resume, {"peer_available": False}),
            (
                SessionState.Interrupted,
                SessionEvent.Resume,
                {"resume_negotiated": False},
            ),
        ]
        for state, event, override in cases:
            with self.subTest(state=state, event=event, override=override):
                with self.assertRaises(StateTransitionError):
                    session_transition(state, event, **conditions(**override))

    def test_file_guards(self):
        cases = [
            (FileState.Pending, FileEvent.Start, {"session_active": False}),
            (FileState.Pending, FileEvent.Start, {"source_valid": False}),
            (FileState.Transferring, FileEvent.Pause, {"chunk_finished": False}),
            (FileState.Transferring, FileEvent.Pause, {"pause_confirmed": False}),
            (FileState.Paused, FileEvent.Resume, {"resume_negotiated": False}),
            (FileState.Interrupted, FileEvent.Resume, {"peer_available": False}),
            (FileState.Interrupted, FileEvent.Resume, {"source_valid": False}),
            (FileState.Interrupted, FileEvent.Resume, {"offset_agreed": False}),
        ]
        for state, event, override in cases:
            with self.subTest(state=state, event=event, override=override):
                with self.assertRaises(StateTransitionError):
                    file_transition(state, event, **conditions(**override))

    def test_retry_requires_all_checks(self):
        state = FileState.Failed
        for name in ("source_valid", "checkpoint_valid", "resume_negotiated"):
            with self.subTest(missing=name):
                with self.assertRaises(StateTransitionError):
                    file_transition(
                        state, FileEvent.Retry, **conditions(**{name: False})
                    )
        self.assertEqual(state, FileState.Failed)

    def test_retry_after_sha256_mismatch_needs_offset_zero(self):
        with self.assertRaises(StateTransitionError):
            file_transition(
                FileState.Failed,
                FileEvent.Retry,
                **conditions(sha256_mismatch=True, offset=4096),
            )
        self.assertEqual(
            file_transition(
                FileState.Failed,
                FileEvent.Retry,
                **conditions(sha256_mismatch=True, offset=0),
            ),
            FileState.Transferring,
        )

    def test_retry_without_mismatch_accepts_nonzero_offset(self):
        self.assertEqual(
            file_transition(
                FileState.Failed,
                FileEvent.Retry,
                **conditions(sha256_mismatch=False, offset=4096),
            ),
            FileState.Transferring,
        )

    def test_retry_without_mismatch_rejects_nonzero_offset(self):
        values = conditions(offset=4096)
        del values["sha256_mismatch"]
        with self.assertRaises(StateTransitionError):
            file_transition(FileState.Failed, FileEvent.Retry, **values)

    def test_retry_with_mismatch_requires_offset_zero(self):
        with self.assertRaises(StateTransitionError):
            file_transition(
                FileState.Failed,
                FileEvent.Retry,
                **conditions(sha256_mismatch=True, offset=4096),
            )
        self.assertEqual(
            file_transition(
                FileState.Failed,
                FileEvent.Retry,
                **conditions(sha256_mismatch=True, offset=0),
            ),
            FileState.Transferring,
        )

    def test_resume_unavailable_keeps_interrupted(self):
        self.assertEqual(
            session_transition(
                SessionState.Interrupted, SessionEvent.ResumeUnavailable
            ),
            SessionState.Interrupted,
        )
        self.assertEqual(
            file_transition(FileState.Interrupted, FileEvent.ResumeUnavailable),
            FileState.Interrupted,
        )

    def test_resume_with_agreements_moves_to_transferring(self):
        self.assertEqual(
            session_transition(
                SessionState.Interrupted, SessionEvent.Resume, **conditions()
            ),
            SessionState.Transferring,
        )
        self.assertEqual(
            file_transition(FileState.Interrupted, FileEvent.Resume, **conditions()),
            FileState.Transferring,
        )

    def test_verification_results(self):
        self.assertEqual(
            file_transition(FileState.Verifying, FileEvent.VerifySuccess),
            FileState.Completed,
        )
        self.assertEqual(
            file_transition(FileState.Verifying, FileEvent.VerifyFailed),
            FileState.Failed,
        )

    def test_skip_from_pending_and_failed(self):
        self.assertEqual(
            file_transition(FileState.Pending, FileEvent.Skip), FileState.Skipped
        )
        self.assertEqual(
            file_transition(FileState.Failed, FileEvent.Skip), FileState.Skipped
        )
        self.assertEqual(
            session_transition(SessionState.Failed, SessionEvent.Skip),
            SessionState.Transferring,
        )

    def test_cancel_does_not_change_completed_file(self):
        state = FileState.Completed
        with self.assertRaises(StateTransitionError):
            file_transition(state, FileEvent.Cancel)
        self.assertEqual(state, FileState.Completed)

    def test_terminal_states_reject_transitions(self):
        for state in (
            SessionState.Completed,
            SessionState.Cancelled,
            SessionState.Rejected,
        ):
            with self.subTest(state=state):
                with self.assertRaises(StateTransitionError):
                    session_transition(state, SessionEvent.Cancel, **conditions())
        for state in (FileState.Completed, FileState.Skipped, FileState.Cancelled):
            with self.subTest(state=state):
                with self.assertRaises(StateTransitionError):
                    file_transition(state, FileEvent.Cancel, **conditions())

    def test_transition_allowed_predicates(self):
        self.assertTrue(
            session_transition_allowed(
                SessionState.AwaitingApproval, SessionState.Transferring
            )
        )
        self.assertTrue(
            file_transition_allowed(FileState.Interrupted, FileState.Interrupted)
        )
        self.assertFalse(
            session_transition_allowed(
                SessionState.Completed, SessionState.Transferring
            )
        )
        self.assertFalse(
            file_transition_allowed(FileState.Completed, FileState.Transferring)
        )

    def test_transition_allowed_rejects_unknown_types(self):
        self.assertFalse(file_transition_allowed("Pending", FileState.Transferring))
        self.assertFalse(
            session_transition_allowed(SessionState.AwaitingApproval, "Transferring")
        )

    def test_unknown_state_or_event_rejected(self):
        with self.assertRaises(StateTransitionError):
            session_transition("AwaitingApproval", SessionEvent.Accept)
        with self.assertRaises(StateTransitionError):
            session_transition(SessionState.AwaitingApproval, "OFFER")
        with self.assertRaises(StateTransitionError):
            file_transition(FileState.Pending, "CHUNK")
        with self.assertRaises(StateTransitionError):
            file_transition(SessionState.Transferring, FileEvent.Start)


if __name__ == "__main__":
    unittest.main()
