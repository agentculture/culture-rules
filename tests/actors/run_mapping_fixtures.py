"""Test data cited from culture-agents' contract 4.1 (``contract/fixtures/valid/error/`` and
``contract/fixtures/valid/run/run_result.*.json``). The bodies are the core's real error
bodies and run results, copied here so these tests need no culture-agents checkout."""

RUN_ID = "thor-culture-agents.run.01JDQ5V7M2K8X9Y0Z1A2B3C4D5"
COMMIT = "3f2a9c1e0b7d4a5f6e8c9b0a1d2e3f4a5b6c7d8e"

# contract/fixtures/valid/error/root.<name>.json
ERROR_BODIES = {
    "limit_reached": {
        "error": {
            "code": "limit_reached",
            "message": (
                "the limit runs_per_repository is 2 and 2 runs are active in "
                "/srv/repos/demo; nothing was queued"
            ),
            "retryable": True,
            "limit": {
                "name": "runs_per_repository",
                "value": 2,
                "active": 2,
                "repo": "/srv/repos/demo",
            },
        }
    },
    "admission_held": {
        "error": {
            "code": "admission_held",
            "message": (
                "the heat signal on thor says hold (level hot, observed at "
                "2026-11-27T09:14:05Z); nothing was queued"
            ),
            "retryable": True,
            "signal": {"name": "heat", "state": "hold", "observed_at": "2026-11-27T09:14:05Z"},
        }
    },
    "unavailable": {
        "error": {
            "code": "unavailable",
            "message": "sandbox gateway is not reachable; start it and retry",
            "retryable": True,
        }
    },
    "denied": {
        "error": {
            "code": "denied",
            "message": "no allow-list entry matches agent, harness and repo; add one to allow",
            "retryable": False,
        }
    },
    "invalid": {
        "error": {
            "code": "invalid",
            "message": "repo must be an absolute path",
            "retryable": False,
            "field": "/repo",
        }
    },
    "unsupported": {
        "error": {
            "code": "unsupported",
            "message": "harness opencode cannot steer a running turn",
            "retryable": False,
            "capability": "steer",
        }
    },
    "not_found": {
        "error": {
            "code": "not_found",
            "message": "no such run",
            "retryable": False,
            "run_id": RUN_ID,
        }
    },
    "incompatible_version": {
        "error": {
            "code": "incompatible_version",
            "message": "core speaks API 3.0, this client speaks 2.0; upgrade culture-agents",
            "retryable": False,
            "client_api_version": "2.0",
            "server_api_version": "3.0",
        }
    },
    "conflict": {
        "error": {
            "code": "conflict",
            "message": "run is not running",
            "retryable": False,
            "run_id": RUN_ID,
        }
    },
    "internal": {
        "error": {
            "code": "internal",
            "message": "unexpected core failure; see the core log",
            "retryable": False,
        }
    },
}

# contract/fixtures/valid/run/run_result.<state>.json
_ENDED = "2026-11-25T10:00:40Z"
RUN_RESULTS = {
    "succeeded": {
        "run_id": RUN_ID,
        "state": "succeeded",
        "summary": "Added test_parse_empty.",
        "branch": f"runs/{RUN_ID}",
        "commits": [COMMIT],
        "ended_at": _ENDED,
        "error": None,
    },
    "failed": {
        "run_id": RUN_ID,
        "state": "failed",
        "summary": None,
        "branch": None,
        "commits": [],
        "ended_at": _ENDED,
        "error": {
            "code": "internal",
            "message": "harness exited with status 1",
            "retryable": False,
        },
    },
    "unknown": {
        "run_id": RUN_ID,
        "state": "unknown",
        "summary": None,
        "branch": None,
        "commits": [],
        "ended_at": _ENDED,
        "error": None,
    },
    "unanswered": {
        "run_id": RUN_ID,
        "state": "unanswered",
        "summary": None,
        "branch": None,
        "commits": [],
        "ended_at": _ENDED,
        "error": None,
    },
    # no fixture exists for these two; same shape as the others
    "cancelled": {
        "run_id": RUN_ID,
        "state": "cancelled",
        "summary": None,
        "branch": None,
        "commits": [],
        "ended_at": _ENDED,
        "error": None,
    },
    "timed_out": {
        "run_id": RUN_ID,
        "state": "timed_out",
        "summary": None,
        "branch": None,
        "commits": [],
        "ended_at": _ENDED,
        "error": None,
    },
}
