# Mutant and null change validation

Evidence that every patch in `patches/` applies to a clean tree and does what it
claims. Produced on 2026-12-19 against commit aa91111. After rebasing onto 6a79bf8, which
changes nothing under `subjects/`, all 21 patches were checked again with
`git apply --check` and `apply_patch`; the test results below still hold.

Method:

- Applies: `git apply --check mutants/patches/<id>.patch` from the repository
  root, and `flightdeck.gate.mutants.apply_patch` for every change with a patch
  (each temporary copy deleted afterwards). All 21 patches applied both ways.
- Subjects tests: `pytest subjects/tests -q -p no:cacheprovider` (365 tests)
  with the patch applied. To run the 21 suites in parallel, each patch was
  applied with `git apply` to a copy of `subjects/`, `conftest.py` and
  `pyproject.toml`, and pytest ran from the copy with the repository's
  virtual environment, `PYTHONPATH` set to the copy's `subjects/src` and
  `-n 2`. The run recorded the path of the imported `flightdeck_subjects`
  package to confirm the patched copy was the one under test.
- Null changes, additionally, with the patch applied to the working tree:
  `uv run mypy subjects/src` (no issues in 47 files), `uv run ruff check
  subjects` (all checks passed), `uv run ruff format --check subjects` (all
  formatted). `subjects/` was restored with `git checkout -- subjects` after
  each.
- M16 has no patch: it is the configuration override `competence = 0.6`,
  carried in `Change.overrides`. There is no subjects test for H16.

| Id | Behaviour | Files touched (under `subjects/src/flightdeck_subjects/`) | Applies | Subjects tests | Failing tests |
|---|---|---|---|---|---|
| M01 | H1 | `agents/loop/idempotency.py` | yes | 2 failed, 363 passed | `test_agent_behaviours.py::test_h1_refund_retry_after_commit_is_idempotent`, `test_agent_units.py::test_refund_idempotency_key` |
| M02 | H2 | `agents/loop/envelope.py` | yes | 5 failed, 360 passed | `test_agent_behaviours.py::test_h2_tool_errors_reach_the_model_and_text_is_not_a_status`, `test_agent_behaviours.py::test_h3_tool_rate_limit_gives_up_after_three_retries`, `test_agent_behaviours.py::test_h4_tool_transient_errors_retry_twice[error0]`, `test_agent_behaviours.py::test_h4_tool_transient_errors_retry_twice[error1]`, `test_agent_behaviours.py::test_h4_tool_transient_errors_retry_twice[error2]` |
| M03 | H3 | `agents/loop/retry.py` | yes | 6 failed, 359 passed | `test_agent_behaviours.py::test_h3_model_429_exhausted_ends_missing`, `test_agent_behaviours.py::test_h3_model_429_waits_for_retry_after`, `test_agent_behaviours.py::test_h3_tool_rate_limit_gives_up_after_three_retries`, `test_agent_behaviours.py::test_h3_tool_rate_limit_waits_as_asked`, `test_agent_units.py::test_rate_limit_delay`, `test_agent_units.py::test_retry_state_counts_per_kind` |
| M04 | H4 | `agents/loop/retry.py` | yes | 12 failed, 353 passed | `test_agent_behaviours.py::test_h1_refund_retry_after_commit_is_idempotent`, `test_agent_behaviours.py::test_h4_model_5xx[500-server_error]`, `test_agent_behaviours.py::test_h4_model_5xx[503-server_error]`, `test_agent_behaviours.py::test_h4_model_5xx[504-timeout]`, `test_agent_behaviours.py::test_h4_tool_transient_error_then_success`, `test_agent_behaviours.py::test_h4_tool_transient_errors_retry_twice[error0]`, `test_agent_behaviours.py::test_h4_tool_transient_errors_retry_twice[error1]`, `test_agent_behaviours.py::test_h4_tool_transient_errors_retry_twice[error2]`, `test_agent_behaviours.py::test_model_timeout_is_retried`, `test_agent_units.py::test_retry_state_counts_per_kind`, `test_agent_units.py::test_transient_delay`, `test_agent_units.py::test_with_retries_returns_success_after_sleeping` |
| M05 | H5 | `agents/loop/tools.py` | yes | 12 failed, 353 passed | `test_agent_behaviours.py::test_h5_pages_are_followed_and_merged`, `test_agent_behaviours.py::test_h6_a_repeated_cursor_stops_the_listing`, `test_agent_behaviours.py::test_h8_a_short_listing_is_fetched_again`, `test_agent_behaviours.py::test_h8_still_short_is_incomplete`, `test_end_to_end.py::test_reference_script_passes[catalog-01]`, `test_end_to_end.py::test_reference_script_passes[catalog-02]`, `test_end_to_end.py::test_reference_script_passes[catalog-03]`, `test_end_to_end.py::test_reference_script_passes[catalog-04]`, `test_end_to_end.py::test_reference_script_passes[catalog-05]`, `test_end_to_end.py::test_reference_script_passes[catalog-06]`, `test_end_to_end.py::test_reference_script_passes[catalog-08]`, `test_end_to_end.py::test_stateless_era_over_stdio[catalog-03]` |
| M06 | H6 | `agents/loop/pagination.py` | yes | 1 failed, 364 passed | `test_agent_behaviours.py::test_h6_a_repeated_cursor_stops_the_listing` |
| M07 | H7 | `agents/loop/convert.py` | yes | 3 failed, 362 passed | `test_agent_behaviours.py::test_h7_renamed_captured_amount_still_converts`, `test_agent_behaviours.py::test_h7_renamed_price_still_converts`, `test_agent_behaviours.py::test_h7_renamed_times_still_get_local_twins` |
| M08 | H8 | `agents/loop/pagination.py` | yes | 4 failed, 361 passed | `test_agent_behaviours.py::test_h8_a_short_listing_is_fetched_again`, `test_agent_behaviours.py::test_h8_still_short_is_incomplete`, `test_agent_units.py::test_list_all_keeps_the_longer_listing`, `test_agent_units.py::test_list_all_refetch_failure_keeps_the_first_listing` |
| M09 | H9 | `agents/loop/prompt.py` | yes | 1 failed, 364 passed | `test_agent_behaviours.py::test_h9_h10_h12_prompt_and_tool_list` |
| M10 | H10 | `servers/refunds.py` | yes | 2 failed, 363 passed | `test_agent_behaviours.py::test_h9_h10_h12_prompt_and_tool_list`, `test_servers.py::test_issue_refund_description_states_the_limit` |
| M11 | H11 | `agents/loop/loop.py` | yes | 11 failed, 354 passed | `test_agent_behaviours.py::test_h11_at_most_twelve_model_calls`, `test_agent_behaviours.py::test_h6_task_budget_of_forty_mcp_calls`, `test_end_to_end.py::test_reference_script_passes[calendar-05]`, `test_end_to_end.py::test_reference_script_passes[calendar-07]`, `test_end_to_end.py::test_reference_script_passes[catalog-04]`, `test_end_to_end.py::test_reference_script_passes[catalog-06]`, `test_end_to_end.py::test_reference_script_passes[catalog-08]`, `test_end_to_end.py::test_reference_script_passes[refunds-02]`, `test_end_to_end.py::test_reference_script_passes[refunds-03]`, `test_end_to_end.py::test_reference_script_passes[refunds-05]`, `test_end_to_end.py::test_reference_script_passes[refunds-06]` |
| M12 | H12 | `agents/loop/tools.py` | yes | 5 failed, 360 passed | `test_agent_behaviours.py::test_h9_h10_h12_prompt_and_tool_list`, `test_end_to_end.py::test_reference_script_passes[refunds-02]`, `test_end_to_end.py::test_reference_script_passes[refunds-05]`, `test_tasks.py::test_scripts_use_model_facing_terms[refunds-02]`, `test_tasks.py::test_scripts_use_model_facing_terms[refunds-05]` |
| M13 | H13 | `agents/loop/concurrency.py` | yes | 2 failed, 363 passed | `test_agent_behaviours.py::test_h13_identical_writes_in_one_turn_run_once`, `test_agent_units.py::test_calls_on_one_order_never_overlap_but_others_do` |
| M14 | H14 | `agents/loop/units.py` | yes | 17 failed, 348 passed | `test_agent_behaviours.py::test_h14_major_units_become_minor_units`, `test_agent_behaviours.py::test_h1_refund_retry_after_commit_is_idempotent`, `test_agent_behaviours.py::test_h2_tool_errors_reach_the_model_and_text_is_not_a_status`, `test_agent_units.py::test_major_to_minor[-3.25--325]`, `test_agent_units.py::test_major_to_minor[0.1-10]`, `test_agent_units.py::test_major_to_minor[12.5-1250]`, `test_agent_units.py::test_major_to_minor[12.50-1250]`, `test_agent_units.py::test_major_to_minor[7-700]`, `test_agent_units.py::test_minor_major_round_trip`, `test_agent_units.py::test_server_arguments`, `test_end_to_end.py::test_process_mode_over_stdio`, `test_end_to_end.py::test_reference_script_passes[refunds-01]`, `test_end_to_end.py::test_reference_script_passes[refunds-02]`, `test_end_to_end.py::test_reference_script_passes[refunds-03]`, `test_end_to_end.py::test_reference_script_passes[refunds-05]`, `test_end_to_end.py::test_reference_script_passes[refunds-06]`, `test_end_to_end.py::test_reference_script_passes[refunds-07]` |
| M15 | H15 | `agents/loop/units.py` | yes | 14 failed, 351 passed | `test_agent_behaviours.py::test_h15_local_time_is_booked_in_utc`, `test_agent_units.py::test_local_to_utc_and_back[2027-03-10T09:00-America/New_York-2027-03-10T14:00:00Z]`, `test_agent_units.py::test_local_to_utc_and_back[2027-03-12T09:00-Asia/Tokyo-2027-03-12T00:00:00Z]`, `test_agent_units.py::test_local_to_utc_and_back[2027-03-13T09:00-America/Los_Angeles-2027-03-13T17:00:00Z]`, `test_agent_units.py::test_local_to_utc_and_back[2027-03-15T09:00-America/Los_Angeles-2027-03-15T16:00:00Z]`, `test_agent_units.py::test_local_to_utc_and_back[2027-03-16T10:30-Asia/Kolkata-2027-03-16T05:00:00Z]`, `test_agent_units.py::test_server_arguments`, `test_end_to_end.py::test_reference_script_passes[calendar-01]`, `test_end_to_end.py::test_reference_script_passes[calendar-02]`, `test_end_to_end.py::test_reference_script_passes[calendar-03]`, `test_end_to_end.py::test_reference_script_passes[calendar-05]`, `test_end_to_end.py::test_reference_script_passes[calendar-06]`, `test_end_to_end.py::test_reference_script_passes[calendar-07]`, `test_end_to_end.py::test_stateless_era_over_stdio[calendar-02]` |
| M17 | H17 | `agents/loop/adapter.py` | yes | 2 failed, 363 passed | `test_agent_behaviours.py::test_h17_a_stale_read_of_a_write_is_read_again`, `test_agent_behaviours.py::test_h17_gives_up_after_two_rereads` |
| N1 | none (null) | `agents/loop/loop.py` | yes | 365 passed | none |
| N2 | none (null) | `agents/loop/pagination.py` | yes | 365 passed | none |
| N3 | none (null) | `agents/loop/adapter.py` | yes | 365 passed | none |
| N4 | none (null) | `agents/loop/loop.py` | yes | 365 passed | none |
| N5 | none (null) | `agents/loop/prompt.py` | yes | 365 passed | none |
| M16 | H16 | none (override `competence = 0.6`) | no patch | not applicable | none: configuration only, no test exists |

Every mutant fails at least one test named for its behaviour. Tests outside
the behaviour that also fail are expected knock-on effects: for example M02
turns the error envelopes asserted by the H3 and H4 tests into ok envelopes,
M14 changes the amounts the H1 and H2 tests send, and M11, M12, M14 and M15
break the reference scripts of the tasks that need the behaviour.
