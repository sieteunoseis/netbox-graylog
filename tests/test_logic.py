def test_normalize(logic):
    assert logic.normalize_name("smsteprdwb8a.ohsu.edu") == "smsteprdwb8a"
    assert logic.normalize_name(" AceyusWebA ") == "aceyusweba"
    assert logic.normalize_name("10.1.2.3") == "10.1.2.3"
    assert logic.normalize_name(None) == ""


def test_derive_status(logic):
    assert logic.derive_status(False, 0) == "inactive"
    assert logic.derive_status(True, 2) == "failing"
    assert logic.derive_status(True, None) == "unknown"


def test_parse_sidecar_collectors(logic):
    row = {
        "node_id": "n1",
        "node_name": "AceyusWebA",
        "sidecar_version": "1.5.1",
        "active": True,
        "last_seen": "2026-12-08T19:05:17.492Z",
        "assignments": [{"collector_id": "c1", "configuration_id": "cfg1"}],
        "node_details": {
            "operating_system": "Windows",
            "ip": "10.0.0.5",
            "status": {
                "status": 2,
                "message": "1 running / 0 stopped / 1 failing",
                "collectors": [{"collector_id": "c1", "status": 2, "message": "Backend finished unexpectedly"}],
            },
        },
    }
    p = logic.parse_sidecar(row, {"c1": "filebeat"}, {"cfg1": "Inform Log Collector"})
    assert p["status"] == "failing" and p["ip_address"] == "10.0.0.5" and p["last_seen"].tzinfo is not None
    assert p["collectors"] == [
        {
            "collector_id": "c1",
            "name": "filebeat",
            "configuration": "Inform Log Collector",
            "status": "failing",
            "message": "Backend finished unexpectedly",
        }
    ]


def test_parse_sidecar_no_details(logic):
    p = logic.parse_sidecar({"node_id": "n2", "node_name": "x", "active": True}, {}, {})
    assert p["status"] == "unknown" and p["collectors"] == []


def test_match_fqdn_and_case(logic):
    by_name, by_ip = logic.index_objects(
        [
            {"kind": "vm", "id": 7, "name": "smsteprdwb8a", "primary_ip": "10.9.9.9", "oob_ip": None},
            {"kind": "vm", "id": 8, "name": "aceyusweba", "primary_ip": None, "oob_ip": None},
        ]
    )
    assert logic.match_object("smsteprdwb8a.ohsu.edu", None, by_name, by_ip) == ("vm", 7)
    assert logic.match_object("AceyusWebA", None, by_name, by_ip) == ("vm", 8)
    assert logic.match_object("renamed-host", "10.9.9.9", by_name, by_ip) == ("vm", 7)
    assert logic.match_object("nothing", "1.1.1.1", by_name, by_ip) is None


def test_device_wins_name_tie(logic):
    by_name, _ = logic.index_objects(
        [
            {"kind": "vm", "id": 1, "name": "x", "primary_ip": None, "oob_ip": None},
            {"kind": "device", "id": 2, "name": "X", "primary_ip": None, "oob_ip": None},
        ]
    )
    assert by_name["x"] == ("device", 2)


def test_missing_transitions_new_and_back(logic):
    assert logic.missing_transitions({"a": False, "b": True}, {"b"}) == ({"a"}, {"b"})


def test_missing_transitions_still_missing_is_noop(logic):
    assert logic.missing_transitions({"a": True}, set()) == (set(), set())


def test_time_chunks(logic):
    from datetime import datetime, timedelta, timezone

    end = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    ch = logic.time_chunks(end - timedelta(hours=30), end)
    assert ch == [(end - timedelta(hours=24), end), (end - timedelta(hours=30), end - timedelta(hours=24))]


def test_coverage_matching_and_sidecar_context(logic):
    objs = [
        {
            "kind": "device",
            "id": 1,
            "name": "msbagw10",
            "role": "Voice Gateway",
            "site": "MSB",
            "tenant": "OHSU",
            "primary_ip": "10.0.0.1",
            "oob_ip": None,
        },
        {
            "kind": "vm",
            "id": 2,
            "name": "informreccti2",
            "role": "Server",
            "site": "DCW",
            "tenant": "OHSU",
            "primary_ip": "10.0.0.2",
            "oob_ip": None,
        },
        {
            "kind": "vm",
            "id": 3,
            "name": "byip",
            "role": "Server",
            "site": "DCW",
            "tenant": "OHSU",
            "primary_ip": "10.0.0.3",
            "oob_ip": "10.0.9.3",
        },
        {
            "kind": "vm",
            "id": 4,
            "name": "inform1",
            "role": "Server",
            "site": "DCW",
            "tenant": "OHSU",
            "primary_ip": "10.0.0.4",
            "oob_ip": None,
        },
    ]
    r = logic.compute_coverage(
        {"msbagw10-g-0-1": 5, "informreccti2.ohsu.edu": 9, "10.0.9.3": 2, "stranger": 40},
        {"10.0.0.3": 3},
        objs,
        {("vm", 4): "missing"},
    )
    assert r["summary"]["matched_by"] == {"name": 1, "suffix": 1, "ip": 1}
    assert [m["name"] for m in r["missing"]] == ["inform1"] and r["missing"][0]["sidecar"] == "missing"
    assert r["unknown_sources"] == [{"source": "stranger", "messages": 40}]


def test_job_in_flight_ignores_stale(logic):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    assert logic.job_in_flight("running", now - timedelta(minutes=2), now) is True
    assert logic.job_in_flight("pending", now - timedelta(minutes=11), now) is False
    assert logic.job_in_flight("completed", now, now) is False


def test_resolve_assignment_clears_dangling(logic):
    # assigned object deleted, no new match -> cleared, so it counts as unmatched
    assert logic.resolve_assignment(("vm", 5), None, current_exists=False) == (None, "cleared")
    # live assignment, no match -> kept
    assert logic.resolve_assignment(("vm", 5), None, current_exists=True) == (("vm", 5), "kept")
    # different match -> reassigned; same match -> unchanged
    assert logic.resolve_assignment(("vm", 5), ("vm", 6), current_exists=False) == (("vm", 6), "reassigned")
    assert logic.resolve_assignment(("vm", 5), ("vm", 5), current_exists=True) == (("vm", 5), None)
    assert logic.resolve_assignment(None, None, current_exists=False) == (None, None)
