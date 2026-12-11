"""Pure mapping rules for the run actor (spec claims c36, c15, c12, c31, c32)."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from culture_rules.actors import run_mapping as rm
from culture_rules.engine.actorport import BLOCKED, COMPLETED, FAILED
from tests.actors.run_mapping_fixtures import COMMIT, ERROR_BODIES, RUN_ID, RUN_RESULTS

CLONE = "https://example.invalid/org/repo.git"
CHECKOUTS = {CLONE: "/srv/repos/demo"}
OTHER_FAILED_STATES = ["failed", "timed_out", "cancelled", "unanswered"]
REFUSED = ["model", "sandbox", "mode", "working_path"]
HOLD_CODES = ["limit_reached", "admission_held", "unavailable"]
K_STATE, K_FINAL, K_NOT_FOUND, K_RUN_ID = "state", "final_message", "not_found", "run_id"
NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)

# What the bridge appends to the instruction for the same inputs: cultureagent
# cultureagent/bridges/core/server.py lines 414 to 434 (``_build_prompt``): the instruction,
# then "\n\n## Bound inputs (engine-resolved, verbatim)\n", then
# json.dumps(extras, indent=2, ensure_ascii=False). The bridge's result contract, which is
# appended after it, is not part of the task.
BRIDGE_TASK = (
    "Fix the parser.\n\n"
    "## Bound inputs (engine-resolved, verbatim)\n"
    "{\n"
    '  "ticket": "SCRUM-23",\n'
    '  "notes": "café ✓",\n'
    '  "labels": [\n'
    '    "a",\n'
    '    "b"\n'
    "  ]\n"
    "}"
)
BRIDGE_INPUT = {
    "instruction": "Fix the parser.",
    "repo": CLONE,
    "head_branch": "main",
    "head_sha": COMMIT,
    "ticket": "SCRUM-23",
    "notes": "café ✓",
    "labels": ["a", "b"],
    "skipped": None,
}


def _pick(name):
    return copy.deepcopy(RUN_RESULTS[name])


# -- c36 / h28: the task ----------------------------------------------------------------


def test_task_matches_the_bridge_layout_and_drops_none_inputs():
    assert rm.build_task(BRIDGE_INPUT) == BRIDGE_TASK


def test_task_is_the_instruction_alone_without_other_inputs():
    task = rm.build_task({"instruction": "Do it.", "repo": CLONE})
    assert task == "Do it."


def test_task_reads_the_instruction_aliases_in_order():
    assert rm.build_task({"prompt": "From prompt."}).startswith("From prompt.")


def test_task_without_an_instruction_is_refused():
    with pytest.raises(rm.StepRefusal, match="no instruction"):
        rm.build_task({"repo": CLONE})


def test_task_at_the_limit_is_accepted():
    task = rm.build_task({"instruction": "x" * rm.TEXT_LIMIT})
    assert len(task) == rm.TEXT_LIMIT


def test_task_one_character_over_the_limit_is_refused_never_cut():
    with pytest.raises(rm.StepRefusal, match="100001"):
        rm.build_task({"instruction": "x" * (rm.TEXT_LIMIT + 1)})


def test_task_with_inputs_over_the_limit_is_refused():
    with pytest.raises(rm.StepRefusal, match="100000"):
        rm.build_task({"instruction": "go", "blob": "y" * rm.TEXT_LIMIT})


# -- repository -------------------------------------------------------------------------


def test_clone_url_maps_to_its_checkout():
    assert rm.checkout_for(CLONE, CHECKOUTS) == "/srv/repos/demo"


def test_clone_url_without_an_entry_is_refused_naming_the_url():
    with pytest.raises(rm.StepRefusal, match="other.git"):
        rm.checkout_for("https://example.invalid/org/other.git", CHECKOUTS)


def test_clone_url_lookup_is_exact():
    with pytest.raises(rm.StepRefusal):
        rm.checkout_for(CLONE + "/", CHECKOUTS)


@pytest.mark.parametrize("repo", [None, "", 5])
def test_missing_repo_is_refused(repo):
    with pytest.raises(rm.StepRefusal, match="repo"):
        rm.checkout_for(repo, CHECKOUTS)


@pytest.mark.parametrize("checkouts", [None, [], "x"])
def test_no_map_refuses_every_url(checkouts):
    with pytest.raises(rm.StepRefusal, match="checkouts"):
        rm.checkout_for(CLONE, checkouts)


# -- c15 / h14: refused settings --------------------------------------------------------


@pytest.mark.parametrize("name", REFUSED)
def test_each_refused_setting_on_the_input_names_the_field(name):
    with pytest.raises(rm.StepRefusal, match=name):
        rm.check_no_settings({name: "x"}, {})


@pytest.mark.parametrize("name", REFUSED)
def test_each_refused_setting_on_the_config_names_the_field(name):
    with pytest.raises(rm.StepRefusal, match=name):
        rm.check_no_settings({}, {name: "x"})


def test_unset_or_none_settings_pass():
    assert rm.check_no_settings({"model": None}, {"mode": None, "other": 1}) is None


# -- c32: the deadline ------------------------------------------------------------------


def test_margin_is_sixty_seconds():
    assert rm.DEADLINE_MARGIN_S == 60


def test_run_deadline_is_the_step_deadline_less_the_margin():
    step = NOW + timedelta(seconds=3600)
    assert rm.run_deadline(step, NOW) == step - timedelta(seconds=60)


def test_run_deadline_with_more_than_the_margin_left_is_accepted():
    step = NOW + timedelta(seconds=61)
    assert rm.run_deadline(step, NOW) == NOW + timedelta(seconds=1)


def test_a_step_with_less_than_the_margin_left_is_refused():
    step = NOW + timedelta(seconds=59)
    with pytest.raises(rm.StepRefusal, match="60"):
        rm.run_deadline(step, NOW)


def test_a_step_already_past_its_deadline_is_refused():
    step = NOW - timedelta(seconds=5)
    with pytest.raises(rm.StepRefusal):
        rm.run_deadline(step, NOW)


def test_naive_datetimes_are_not_accepted():
    with pytest.raises(ValueError, match="timezone"):
        rm.run_deadline(datetime(2026, 12, 9, 13, 0, 0), NOW)


def test_deadline_text_is_utc_rfc3339_in_whole_seconds():
    moment = datetime(2026, 12, 9, 14, 0, 5, 999999, tzinfo=timezone(timedelta(hours=2)))
    assert rm.deadline_text(moment) == "2026-12-09T12:00:05Z"


# -- c12 / h10: terminal states ---------------------------------------------------------


def test_succeeded_completes_with_the_run_outputs():
    result = _pick("succeeded")
    result[K_FINAL] = "All done."
    mapped = rm.map_run_result(result)
    assert mapped.outcome == COMPLETED
    assert dict(mapped.output) == {
        K_RUN_ID: RUN_ID,
        K_STATE: "succeeded",
        K_FINAL: "All done.",
        "branch": f"runs/{RUN_ID}",
        "commits": [COMMIT],
    }


def test_succeeded_without_final_message_has_none_never_the_summary():
    mapped = rm.map_run_result(_pick("succeeded"))
    assert mapped.outcome == COMPLETED
    assert mapped.output[K_FINAL] is None


def test_succeeded_drops_the_other_fields():
    mapped = rm.map_run_result(_pick("succeeded"))
    assert "summary" not in mapped.output
    assert "ended_at" not in mapped.output


def test_succeeded_with_no_commit_completes_when_a_commit_is_not_required():
    result = _pick("succeeded")
    result.update(commits=[], branch=None)
    assert rm.map_run_result(result).outcome == COMPLETED


def test_require_commit_fails_a_succeeded_run_with_no_commit():
    result = _pick("succeeded")
    result.update(commits=[], branch=None)
    mapped = rm.map_run_result(result, require_commit=True)
    assert mapped.outcome == FAILED
    assert mapped.retryable is False
    assert RUN_ID in mapped.error
    assert "commit" in mapped.error


def test_require_commit_passes_a_succeeded_run_with_a_commit():
    assert rm.map_run_result(_pick("succeeded"), require_commit=True).outcome == COMPLETED


def test_failed_fails_the_step_with_the_core_error():
    mapped = rm.map_run_result(_pick("failed"))
    assert mapped.outcome == FAILED
    assert "harness exited with status 1" in mapped.error
    assert mapped.error.startswith("failed")


@pytest.mark.parametrize(K_STATE, OTHER_FAILED_STATES)
def test_every_other_terminal_state_fails_the_step_naming_run_and_state(state):
    mapped = rm.map_run_result(_pick(state))
    assert mapped.outcome == FAILED
    assert RUN_ID in mapped.error
    assert state in mapped.error


def test_unknown_is_not_retried_without_the_idempotent_mark():
    mapped = rm.map_run_result(_pick("unknown"))
    assert mapped.outcome == FAILED
    assert mapped.retryable is False


def test_unknown_may_be_retried_when_the_step_is_idempotent():
    mapped = rm.map_run_result(_pick("unknown"), idempotent=True)
    assert mapped.outcome == FAILED
    assert mapped.retryable is True


@pytest.mark.parametrize(K_STATE, OTHER_FAILED_STATES)
def test_idempotent_mark_changes_nothing_for_the_other_states(state):
    plain = rm.map_run_result(_pick(state))
    marked = rm.map_run_result(_pick(state), idempotent=True)
    assert plain.retryable == marked.retryable


@pytest.mark.parametrize(K_STATE, ["queued", "running", "cancelling"])
def test_an_active_state_changes_nothing(state):
    assert rm.map_run_result({K_RUN_ID: RUN_ID, K_STATE: state}) is None


def test_an_unrecognised_state_is_a_programming_error():
    with pytest.raises(ValueError, match="bogus"):
        rm.map_run_result({K_RUN_ID: RUN_ID, K_STATE: "bogus"})


# -- c31: refusals ----------------------------------------------------------------------


@pytest.mark.parametrize("code", HOLD_CODES)
def test_submit_holds_leave_the_step_blocked(code):
    mapped = rm.map_submit_error(ERROR_BODIES[code])
    assert mapped.outcome == BLOCKED
    assert code in mapped.error


@pytest.mark.parametrize(
    "code",
    [
        "denied",
        "invalid",
        "unsupported",
        K_NOT_FOUND,
        "incompatible_version",
        "conflict",
        "internal",
    ],
)
def test_submit_refusals_fail_the_step_not_retried_with_the_code(code):
    mapped = rm.map_submit_error(ERROR_BODIES[code])
    assert mapped.outcome == FAILED
    assert mapped.retryable is False
    assert mapped.error.startswith(code)
    assert ERROR_BODIES[code]["error"]["message"] in mapped.error


def test_submit_invalid_names_the_field_and_unsupported_the_capability():
    assert "/repo" in rm.map_submit_error(ERROR_BODIES["invalid"]).error
    assert "steer" in rm.map_submit_error(ERROR_BODIES["unsupported"]).error


def test_submit_incompatible_version_names_both_versions():
    error = rm.map_submit_error(ERROR_BODIES["incompatible_version"]).error
    assert "2.0" in error
    assert "3.0" in error


def test_a_core_that_does_not_answer_a_submit_leaves_the_step_blocked():
    mapped = rm.core_unreachable()
    assert mapped.outcome == BLOCKED


def test_an_unrecognised_code_fails_the_submit_not_retried():
    mapped = rm.map_submit_error({"error": {"code": "novel", "message": "m", "retryable": True}})
    assert mapped.outcome == FAILED
    assert mapped.retryable is False


def test_a_body_that_is_not_an_error_fails_the_submit_not_retried():
    mapped = rm.map_submit_error({"unexpected": 1})
    assert mapped.outcome == FAILED
    assert mapped.retryable is False


def test_every_contract_error_code_is_in_the_submit_table():
    assert set(ERROR_BODIES) == set(rm.SUBMIT_BLOCKED) | set(rm.SUBMIT_FAILED)


# -- c31: while the step waits ---------------------------------------------------------


def test_waiting_core_or_store_that_does_not_answer_changes_nothing():
    assert rm.map_wait_error(None) is None


@pytest.mark.parametrize("code", ["unavailable", "limit_reached", "admission_held"])
def test_waiting_unavailable_changes_nothing(code):
    assert rm.map_wait_error(ERROR_BODIES[code]) is None


def test_waiting_on_a_run_the_core_no_longer_knows_fails_the_step():
    mapped = rm.map_wait_error(ERROR_BODIES[K_NOT_FOUND])
    assert mapped.outcome == FAILED
    assert mapped.retryable is False
    assert RUN_ID in mapped.error
    assert mapped.error.startswith(K_NOT_FOUND)


@pytest.mark.parametrize("code", ["denied", "incompatible_version", "internal", "invalid"])
def test_waiting_other_refusals_fail_the_step_not_retried(code):
    mapped = rm.map_wait_error(ERROR_BODIES[code])
    assert mapped.outcome == FAILED
    assert mapped.retryable is False
