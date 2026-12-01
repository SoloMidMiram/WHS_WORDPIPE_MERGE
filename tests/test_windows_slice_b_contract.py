"""Frozen offline scripts and expected dispositions for CLI-01 slot 2."""

VECTORS = (
    ("associate_verify_register_resume", "admitted"),
    ("attribute_or_nested_job_rejected", "no_runnable_member"),
    ("supervisor_lost_before_create_returns", "sealed_unverified"),
    ("supervisor_lost_before_ack", "contained_unverified"),
    ("watchdog_lost_last_duplicate_closed", "blocked_unverified"),
    ("nested_short_lived_orphan_bound_and_signalled", "verified"),
    ("same_pid_distinct_creation_times_both_signalled", "two_verified_members"),
    ("empty_current_list_unmatched_total", "unverified"),
    ("missing_notice_complete_independent_proof", "verified"),
    ("missing_handle_or_failed_query_clean_counters", "unverified"),
    ("ceiling_during_cleanup_or_write", "late_output_fenced"),
    ("private_sender_original_deadlines_forced_kill", "cancellation_failed"),
)
