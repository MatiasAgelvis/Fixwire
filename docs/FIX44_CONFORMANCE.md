# FIX 4.4 Conformance Matrix

**Status:** M6 deliverable. Each requirement below names the test that proves
it, or is explicitly marked as not yet proven.

## Scope

This matrix covers the **session layer** of FIX 4.4: framing, the standard
header, session messages (Logon, Logout, Heartbeat, TestRequest,
ResendRequest, SequenceReset, Reject), sequence-number handling, and the
initiator/acceptor roles.

It does **not** cover application-message semantics (orders, executions,
market data) — those belong to the API layer, not the session engine. It also
excludes transport concerns (TCP, TLS, WebSocket), which are covered by M4 and
M7 and are not part of FIX 4.4 itself. Message types that use repeating groups
(market data, allocations, multi-leg orders) are outside both this matrix and
the current message model; see `TODO.md`.

## How to read this

Status values:

| Status | Meaning |
|---|---|
| **Covered** | The behaviour exists and the named test asserts it. |
| **Partial** | Part of the requirement is proven; the remainder is named in the row. |
| **Missing** | No behaviour and no test yet. It appears in the backlog at the end. |

Test IDs are pytest node IDs with the `tests/` prefix omitted: `core/...` is under `tests/unit/core/`, `test_runner.py` is under `tests/unit/`, and `integration/...` is under `tests/integration/`. So

```
core/test_session.py::TestFIXSessionIncomingSequence::test_gap_sends_resend_request
```

runs with

```
python -m pytest tests/unit/core/test_session.py::TestFIXSessionIncomingSequence::test_gap_sends_resend_request
```

**Rule:** no requirement may move to *Covered* without a named test. If a
behaviour changes, the row and its test change in the same commit.

## Summary

| Area | Rows | Covered | Partial | Missing |
|---|---:|---:|---:|---:|
| Framing and checksum | 10 | 10 | 0 | 0 |
| Header and required fields | 4 | 4 | 0 | 0 |
| Logon and session establishment | 8 | 8 | 0 | 0 |
| Heartbeat and TestRequest | 6 | 6 | 0 | 0 |
| Logout | 4 | 4 | 0 | 0 |
| Sequence numbers | 8 | 8 | 0 | 0 |
| Resend and GapFill | 11 | 11 | 0 | 0 |
| Roles | 3 | 3 | 0 | 0 |
| Reject | 2 | 2 | 0 | 0 |
| **Total** | **56** | **56** | **0** | **0** |

---

## 1. Framing and checksum

| ID | Requirement | Status | Test |
|---|---|---|---|
| F-01 | BeginString is `FIX.4.4` | Covered | `core/test_parser.py::TestFIXParserStrictMode::test_strict_mode_rejects_invalid_begin_string` proves a non-`FIX.` prefix is rejected at framing. The session refuses any other version: `core/test_inbound_validation.py::TestBeginStringPolicy::test_a_foreign_version_ends_the_session` shows a `FIX.4.2` message answered with a Logout and `ERROR`, `core/test_inbound_validation.py::TestBeginStringPolicy::test_a_foreign_version_consumes_no_sequence_number` shows the gate runs before the sequence is adopted, and `core/test_inbound_validation.py::TestBeginStringPolicy::test_the_logout_is_addressed_to_the_peer_that_sent_it` covers the acceptor before it knows the peer. Policy: a 4.4 session speaks only `FIX.4.4`; the parser stays tolerant so the offending message is still readable enough to address that Logout. |
| F-02 | Bytes before a message are skipped, not fatal | Covered | `core/test_parser.py::TestFIXParserBasic::test_parse_with_garbage_before` |
| F-03 | BodyLength (9) matches the actual body span | Covered | `core/test_parser.py::TestFIXParserBodyLength::test_correct_body_length_is_accepted`, `core/test_parser.py::TestFIXParserBodyLength::test_mismatch_is_rejected_in_strict_mode`, `core/test_parser.py::TestFIXParserBodyLength::test_mismatch_is_logged_and_delivered_in_lenient_mode`, `core/test_parser.py::TestFIXParserBodyLength::test_a_mismatch_does_not_desynchronise_the_next_message`. Strict parse errors surface as a session teardown: `test_runner.py::TestFIXSessionRunnerReaderTask::test_reader_session_parse_failure_sets_error_status`. |
| F-04 | CheckSum (10) is the last field and equals `sum(bytes) % 256` | Covered | `core/test_message.py::TestFIXMessageSerialization::test_serialize_checksum`, `core/test_parser.py::TestFIXParserChecksumValidation::test_checksum_valid` |
| F-05 | A bad checksum is rejected in strict mode | Covered | `core/test_parser.py::TestFIXParserChecksumValidation::test_checksum_strict_invalid_raises` |
| F-06 | Multiple messages in one read are parsed in order | Covered | `core/test_parser.py::TestFIXParserBasic::test_parse_multiple_messages`, `core/test_session.py::TestFIXSessionMessageHandling::test_multiple_messages_processed` |
| F-07 | An incomplete message is buffered, not dispatched | Covered | `core/test_parser.py::TestFIXParserBasic::test_parse_incomplete_message`, `test_chaos.py::TestDropMidMessage::test_partial_message_is_not_dispatched` |
| F-08 | A new connection starts a new byte stream | Covered | `core/test_parser.py::TestFIXParserReset::test_reset_discards_a_partial_message`, `test_chaos.py::TestDropMidMessage::test_stale_bytes_do_not_survive_a_reconnect` |
| F-09 | Standard header fields appear in standard order | Covered | `core/test_message.py::TestFIXMessageHeaderOrder::test_sending_time_is_placed_in_the_header`, `core/test_message.py::TestFIXMessageHeaderOrder::test_poss_dup_and_orig_sending_time_stay_in_the_header`, `core/test_message.py::TestFIXMessageHeaderOrder::test_body_fields_keep_their_insertion_order` |
| F-10 | An oversized message cannot exhaust memory | Covered | `core/test_parser.py::TestFIXParserConfig::test_oversized_message_is_rejected_in_strict_mode`, `core/test_parser.py::TestFIXParserConfig::test_unterminated_message_cannot_grow_past_the_cap` |

## 2. Header and required fields

| ID | Requirement | Status | Test |
|---|---|---|---|
| H-01 | Every message carries 35, 49, 56, 34, 52 and a 10 checksum | Covered | `core/test_parser.py::TestFIXParserStrictMode::test_strict_mode_rejects_message_without_msg_type` exercises the strict validator that checks the whole header set. |
| H-02 | Message-specific required fields are enforced for session messages; application schemas are not the session's to enforce | Covered | Session rows are enforced: `core/test_inbound_validation.py::TestRequiredTags::test_missing_required_tag_is_rejected` and `core/test_inbound_validation.py::TestRequiredTags::test_logon_missing_a_required_tag_is_rejected`. Application rows in `REQUIRED_TAGS` are reference data: `core/test_inbound_validation.py::TestRequiredTags::test_an_incomplete_application_message_passes_through` shows an incomplete `NewOrderSingle` dispatched untouched, because the rules are conditional (OrderQty depends on OrdType) and belong to the API layer. |
| H-03 | Inbound CompIDs match the configured session | Covered | `core/test_inbound_validation.py::TestCompIDs::test_message_for_another_target_is_rejected`, `core/test_inbound_validation.py::TestCompIDs::test_message_from_an_unexpected_sender_is_rejected` |
| H-04 | Reject (3) carries RefSeqNum, RefTagID, RefMsgType, SessionRejectReason | Covered | `core/test_inbound_validation.py::TestRequiredTags::test_missing_required_tag_is_rejected` asserts all four fields on an engine-sent Reject. |

## 3. Logon and session establishment

| ID | Requirement | Status | Test |
|---|---|---|---|
| L-01 | The initiator sends a Logon; the acceptor answers it | Covered | `core/test_session.py::TestFIXSessionLogonBaseline::test_initiator_logon_sets_baseline`, `core/test_session.py::TestFIXSessionLogonBaseline::test_acceptor_logon_sets_baseline`, `integration/test_runner_e2e.py::test_two_runners_exchange_logon_heartbeat_logout_over_websocket` |
| L-02 | The acceptor learns the peer's identity from the Logon | Covered | `core/test_session.py::TestFIXSessionLogonAdmission::test_rejection_logout_targets_the_peer` |
| L-03 | Logon carries EncryptMethod (98) and HeartBtInt (108) | Covered | `core/test_factory.py::TestFIXMessageFactorySessionMessages::test_create_logon` (outbound), `core/test_inbound_validation.py::TestRequiredTags::test_logon_missing_a_required_tag_is_rejected` (inbound) |
| L-04 | EncryptMethod is 0 (none) | Covered | `core/test_session.py::TestFIXSessionLogonValues::test_acceptor_rejects_nonzero_encrypt_method`, `core/test_session.py::TestFIXSessionLogonValues::test_initiator_rejects_nonzero_encrypt_method_in_the_response`, `core/test_session.py::TestFIXSessionLogonValues::test_malformed_encrypt_method_is_rejected`, `core/test_session.py::TestFIXSessionLogonValues::test_zero_encrypt_method_is_accepted` |
| L-05 | ResetSeqNumFlag (141=Y) resets counters on both sides | Covered | Outbound reset: `core/test_session.py::TestFIXSessionSequenceNumbers::test_connect_resets_sequence_numbers_when_configured`, `core/test_sequence_persistence.py::TestSequencePersistence::test_reset_seq_num_ignores_persisted_numbers`. Inbound reset: `core/test_session.py::TestFIXSessionResetSeqNumOnLogon::test_acceptor_resets_when_the_peer_asks`, `core/test_session.py::TestFIXSessionResetSeqNumOnLogon::test_reset_clears_the_outbox`, `core/test_session.py::TestFIXSessionResetSeqNumOnLogon::test_initiator_reset_clears_the_outbox`. Continuity without the flag: `core/test_session.py::TestFIXSessionResetSeqNumOnLogon::test_acceptor_keeps_persisted_numbers_without_the_flag`. |
| L-06 | No application traffic before the session is established | Covered | Outbound: `core/test_session.py::TestFIXSessionSendGuard::test_rejects_application_message_when_disconnected`. Inbound: `core/test_inbound_validation.py::TestPreLogonTraffic::test_application_message_before_logon_is_dropped`, `core/test_inbound_validation.py::TestPreLogonTraffic::test_heartbeat_before_logon_is_dropped`, `core/test_inbound_validation.py::TestPreLogonTraffic::test_test_request_before_logon_is_not_answered`. Handshake messages stay allowed: `core/test_inbound_validation.py::TestPreLogonTraffic::test_logout_before_logon_is_processed`, `core/test_inbound_validation.py::TestPreLogonTraffic::test_reject_before_logon_is_allowed`. |
| L-07 | A second Logon on a live connection is rejected | Covered | `core/test_session.py::TestFIXSessionDuplicateLogon::test_second_logon_queues_a_logout`, `core/test_session.py::TestFIXSessionDuplicateLogon::test_second_logon_does_not_echo_a_logon`, `core/test_session.py::TestFIXSessionDuplicateLogon::test_second_logon_is_not_dispatched` |
| L-08 | Admission policy can veto a Logon | Covered | `core/test_session.py::TestFIXSessionLogonAdmission::test_validator_can_reject_logon`, `core/test_session.py::TestFIXSessionLogonAdmission::test_validator_can_accept_logon` |

## 4. Heartbeat and TestRequest

| ID | Requirement | Status | Test |
|---|---|---|---|
| HB-01 | Send a Heartbeat when nothing has been sent for HeartBtInt | Covered | `core/test_session.py::TestFIXSessionHeartbeatSend::test_sends_heartbeat_when_idle`, `test_runner.py::TestFIXSessionRunnerHeartbeat::test_heartbeat_loop_sends_idle_heartbeat` |
| HB-02 | Probe a silent peer with TestRequest after the grace window | Covered | `core/test_session.py::TestFIXSessionHeartbeatDecision::test_probes_after_grace_window`, `core/test_session.py::TestFIXSessionHeartbeatDecision::test_sends_test_request_when_peer_silent` |
| HB-03 | An unanswered TestRequest terminates the session | Covered | `core/test_session.py::TestFIXSessionHeartbeatDecision::test_sets_error_when_test_request_unanswered`, `core/test_session.py::TestFIXSessionHeartbeatDecision::test_heartbeat_timeout_queues_logout`, `test_runner.py::TestFIXSessionRunnerHeartbeat::test_heartbeat_probes_silent_peer` |
| HB-04 | The Heartbeat answering a TestRequest echoes TestReqID (112) | Covered | `core/test_session.py::TestFIXSessionMessageHandling::test_test_request_sends_heartbeat_response` |
| HB-05 | An echoed Heartbeat clears the pending probe | Covered | `core/test_session.py::TestFIXSessionMessageHandling::test_receive_heartbeat_clears_test_request` |
| HB-06 | HeartBtInt = 0 disables heartbeats | Covered | `core/test_session.py::TestFIXSessionHeartbeatDisabled::test_zero_interval_disables_peer_liveness`, `core/test_session.py::TestFIXSessionHeartbeatDisabled::test_zero_interval_disables_idle_heartbeat`; negative intervals are rejected by `core/test_session.py::TestFIXSessionConfigValidation::test_negative_heartbeat_interval_is_rejected`. |

## 5. Logout

| ID | Requirement | Status | Test |
|---|---|---|---|
| O-01 | Either side may initiate Logout; the peer replies before closing | Covered | `test_runner.py::TestFIXSessionRunnerDisconnect::test_disconnect_sends_logout_when_logged_on`, `core/test_session.py::TestFIXSessionMessageHandling::test_logout_response_transitions_status` |
| O-02 | The initiator bounds the wait, then disconnects | Covered | `test_runner.py::TestFIXSessionRunnerDisconnect::test_disconnect_forces_disconnected_on_logout_timeout` |
| O-03 | A peer's Logout ends the session | Covered | `test_runner.py::TestFIXSessionRunnerTeardown::test_peer_initiated_logout_tears_down_engine` |
| O-04 | Queued outbound messages drain before the close | Covered | `test_runner.py::TestFIXSessionRunnerTeardown::test_stop_drains_queue_before_closing` |

## 6. Sequence numbers

| ID | Requirement | Status | Test |
|---|---|---|---|
| S-01 | Outgoing MsgSeqNum increments by one per message | Covered | `core/test_session.py::TestFIXSessionSequenceNumbers::test_next_seq_num_increments` |
| S-02 | An incoming MsgSeqNum equal to expected is processed and advances | Covered | `core/test_session.py::TestFIXSessionIncomingSequence::test_accepts_expected_sequence`, `core/test_session.py::TestFIXSessionIncomingSequence::test_accepts_ordered_stream` |
| S-03 | A higher MsgSeqNum requests the missing range and is not dispatched | Covered | `core/test_session.py::TestFIXSessionIncomingSequence::test_gap_sends_resend_request`, `core/test_session.py::TestFIXSessionIncomingSequence::test_gap_does_not_dispatch_message` |
| S-04 | A lower MsgSeqNum without PossDupFlag terminates the session | Covered | `core/test_session.py::TestFIXSessionIncomingSequence::test_low_sequence_logs_out`, `test_runner.py::TestFIXSessionRunnerTeardown::test_seq_too_low_logout_reaches_the_wire` |
| S-05 | A lower MsgSeqNum with PossDupFlag=Y is ignored | Covered | `core/test_session.py::TestFIXSessionIncomingSequence::test_duplicate_ignored_when_poss_dup` |
| S-06 | Logon and SequenceReset are exempt from the incoming check | Covered | `core/test_session.py::TestFIXSessionIncomingSequence::test_logon_exempt_from_sequence_check` |
| S-07 | Numbers survive a reconnect; only 141 resets them | Covered | `core/test_session.py::TestFIXSessionSequenceNumbers::test_connect_preserves_sequence_numbers_by_default`, `core/test_sequence_persistence.py::TestSequencePersistence::test_connect_resumes_outgoing_from_the_store`, `test_runner.py::TestFIXSessionRunnerReconnect::test_preserves_sequence_numbers_across_reconnect` |
| S-08 | Sequence state is persisted before the message can leave | Covered | `core/test_sequence_persistence.py::TestSequencePersistence::test_send_persists_outgoing_before_queueing`, `test_chaos.py::TestCrashBetweenWrites::test_crash_after_sequence_before_outbox_leaves_a_gap` |

## 7. Resend and GapFill

| ID | Requirement | Status | Test |
|---|---|---|---|
| G-01 | A ResendRequest range is answered with the original messages | Covered | `core/test_resend.py::TestResendReplay::test_single_message_is_replayed_as_a_duplicate`, `core/test_resend.py::TestResendReplay::test_a_range_keeps_the_original_sequence_numbers` |
| G-02 | Replays carry PossDupFlag=Y and OrigSendingTime; SendingTime is refreshed | Covered | `core/test_resend.py::TestResendReplay::test_orig_sending_time_holds_the_original_timestamp` |
| G-03 | EndSeqNo=0 means through the last message sent | Covered | `core/test_resend.py::TestResendReplay::test_end_seq_zero_means_up_to_the_last_message_sent` |
| G-04 | Administrative messages are gap-filled, not replayed | Covered | `core/test_resend.py::TestResendGapFill::test_every_administrative_message_is_gap_filled`, `core/test_resend.py::TestResendGapFill::test_administrative_messages_between_app_messages` |
| G-05 | Missing, pruned, and unreadable entries are gap-filled | Covered | `core/test_resend.py::TestResendGapFill::test_a_pruned_head_is_gap_filled`, `core/test_resend.py::TestResendGapFill::test_an_unreadable_record_is_gap_filled`, `core/test_resend.py::TestResendGapFill::test_nothing_stored_at_all_is_a_single_gap_fill` |
| G-06 | A resend consumes no outgoing sequence number | Covered | `core/test_resend.py::TestResendReplay::test_resend_advances_neither_the_counter_nor_the_store` |
| G-07 | GapFill carries the position it covers and only advances | Covered | `core/test_resend.py::TestResendGapFill::test_a_pruned_head_is_gap_filled`, `core/test_session.py::TestFIXSessionSequenceResetSemantics::test_gap_fill_advances_when_ahead`, `core/test_session.py::TestFIXSessionSequenceResetSemantics::test_stale_gap_fill_is_ignored` |
| G-08 | SequenceReset (123=N) may move backwards | Covered | `core/test_session.py::TestFIXSessionSequenceResetSemantics::test_reset_may_move_backwards` |
| G-09 | A malformed SequenceReset is rejected and leaves the baseline alone | Covered | `core/test_session.py::TestFIXSessionSequenceResetSemantics::test_malformed_reset_is_rejected_and_leaves_the_baseline_alone` |
| G-10 | Inbound OrigSendingTime is no later than SendingTime | Covered | `core/test_inbound_validation.py::TestOrigSendingTime::test_orig_sending_time_after_sending_time_is_rejected`, `core/test_inbound_validation.py::TestOrigSendingTime::test_orig_sending_time_before_sending_time_is_accepted`, `core/test_inbound_validation.py::TestOrigSendingTime::test_orig_sending_time_equal_is_accepted`, `core/test_inbound_validation.py::TestOrigSendingTime::test_malformed_orig_sending_time_is_rejected` |
| G-11 | PossResend (97) is understood | Covered | `core/test_message.py::TestFIXMessagePropertiesExtended::test_poss_resend`, `core/test_message.py::TestFIXMessagePropertiesExtended::test_poss_resend_false`, `core/test_inbound_validation.py::TestPossResend::test_poss_resend_is_exposed_to_the_application` |

## 8. Roles

| ID | Requirement | Status | Test |
|---|---|---|---|
| R-01 | The initiator opens the session; the acceptor answers | Covered | `core/test_session.py::TestFIXSessionLogonByRole::test_initiator_consumes_a_logon_while_connecting`, `test_runner.py::TestFIXSessionRunnerRole`, `test_server.py::TestFIXServerAccept::test_served_session_is_an_acceptor`, `integration/test_runner_e2e.py::test_two_runners_exchange_logon_heartbeat_logout_over_websocket` |
| R-02 | A wrong-role lifecycle call fails before any side effect | Covered | `core/test_session.py::TestFIXSessionRole::test_acceptor_cannot_initiate_a_logon`, `test_runner.py::TestFIXSessionRunnerRole::test_connect_refuses_an_acceptor_before_opening_the_wire`, `test_runner.py::TestFIXSessionRunnerRole::test_accept_refuses_an_initiator_before_spawning_tasks` |
| R-03 | At most one live session per identity | Covered | `test_server.py::TestFIXServerDuplicateLogon::test_duplicate_logon_is_rejected`, `test_server.py::TestFIXServerDuplicateLogon::test_distinct_identities_both_active` |

## 9. Reject

| ID | Requirement | Status | Test |
|---|---|---|---|
| J-01 | A received Reject is logged without leaking its free text; the session survives | Covered | `core/test_redaction.py::TestRejectTextIsNotLogged::test_reject_text_is_omitted` proves logging and redaction. `core/test_inbound_validation.py::TestSessionContinues::test_session_survives_an_inbound_reject` asserts the session stays `LOGGED_ON`, advances its baseline, and keeps dispatching. |
| J-02 | The engine sends a Reject for session-level errors it can name | Covered | RequiredTagMissing and CompID problems are proven by `core/test_inbound_validation.py::TestRequiredTags::test_missing_required_tag_is_rejected` and `core/test_inbound_validation.py::TestCompIDs::test_message_for_another_target_is_rejected`. Reason 6 (format) is proven by `core/test_inbound_validation.py::TestFieldValues::test_unparseable_number_produces_a_reject` and `core/test_inbound_validation.py::TestFieldValues::test_bad_enum_value_produces_a_reject`; reason 5 (out of range) by `core/test_inbound_validation.py::TestFieldValues::test_out_of_range_number_produces_a_reject`. The session survives: `core/test_inbound_validation.py::TestFieldValues::test_a_value_reject_does_not_end_the_session`. Application body fields stay the API layer's job, and a Reject is never answered with a Reject. |

---

## Backlog produced by this matrix

No row is Partial or Missing. Two items surfaced while auditing the matrix
that are not single spec requirements, so they are tracked where they
belong:

- **Application schemas.** Conditional required fields and value domains
  (an `OrdType` decides whether `OrderQty` is required) are the API layer's
  job, not the session's. That layer does not exist yet: it is the gateway
  milestone tracked under *Beyond V1.0* in `MILESTONES.md`, and
  `REQUIRED_TAGS` already carries the reference rows it will need.
- **Reconnect baseline.** On reconnect the peer's Logon MsgSeqNum becomes
  the expected incoming number, so messages missed while disconnected are
  never requested. See `docs/KNOWN_ISSUES.md` under Session › Recovery.
