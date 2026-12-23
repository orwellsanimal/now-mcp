from pathlib import Path

import pytest

from now_config import verbs

FIXTURE = Path(__file__).parent / "fixtures" / "instance-config"


@pytest.fixture(autouse=True)
def snapshot():
    verbs.use_snapshot(FIXTURE)
    yield
    verbs.use_snapshot(None)


def test_field_exists_walks_super_class():
    r = verbs.now_field_exists("incident", "cmdb_ci")
    assert r["exists"] is True
    assert r["inherited_from"] == "task"
    assert r["reference"] == "cmdb_ci"


def test_field_defined_directly_has_no_inherited_from():
    r = verbs.now_field_exists("incident", "caller_id")
    assert r == {
        "exists": True,
        "internal_type": "reference",
        "reference": "sys_user",
        "mandatory": True,
        "read_only": False,
        "column_label": "Caller",
    }


def test_field_missing_vs_table_missing_are_distinguished():
    assert "not defined on 'incident'" in verbs.now_field_exists("incident", "nope")["reason"]
    assert "not in snapshot" in verbs.now_field_exists("incidnet", "state")["reason"]


def test_table_columns_raises_on_unknown_table():
    with pytest.raises(ValueError):
        verbs.now_table_columns("incidnet")


def test_table_columns_inherited_marks_source_and_skips_overridden():
    rows = verbs.now_table_columns("incident", include_inherited=True)
    by_element = {r["element"]: r for r in rows}
    assert "_inherited_from" not in by_element["state"]  # incident's own wins
    assert by_element["number"]["_inherited_from"] == "task"


def test_choice_values_inherited_and_active_only_by_default():
    rows = verbs.now_choice_values("incident", "state")
    assert rows == [{"value": "1", "label": "Open", "_inherited_from": "task"}]
    all_rows = verbs.now_choice_values("incident", "state", include_inactive=True)
    assert [r["value"] for r in all_rows] == ["1", "7"]
    assert all_rows[1]["inactive"] is True


def test_choice_values_raises_when_no_list():
    with pytest.raises(ValueError):
        verbs.now_choice_values("incident", "caller_id")


def test_role_scope_property_catalog():
    assert verbs.now_role_exists("itil")["exists"] is True
    assert verbs.now_role_exists("nope") == {"exists": False}
    assert verbs.now_scope_info("sn_example")["version"] == "1.0.0"
    assert verbs.now_property("glide.example.flag")["value"] == "true"
    item = verbs.now_catalog_item("Example Laptop")
    assert item["sys_id"] == "6" * 32
    assert verbs.now_catalog_item("6" * 32)["name"] == "Example Laptop"
    for call, arg in [
        (verbs.now_scope_info, "sn_nope"),
        (verbs.now_property, "nope"),
        (verbs.now_catalog_item, "nope"),
    ]:
        with pytest.raises(ValueError):
            call(arg)


def test_snapshot_env_var(monkeypatch, tmp_path):
    verbs.use_snapshot(None)
    monkeypatch.setenv("INSTANCE_CONFIG_ROOT", str(FIXTURE))
    monkeypatch.chdir(tmp_path)  # no ancestor snapshot to fall back on
    assert verbs.now_role_exists("itil")["exists"] is True


# --- now_script_include (servicenow-coder#238) --------------------------------

def test_script_include_by_api_name():
    assert verbs.now_script_include("global.Utils") == {
        "exists": True,
        "matches": [{
            "api_name": "global.Utils", "name": "Utils", "scope": "global", "sys_id": "1" * 32, "active": True,
            "access": "public", "caller_access": "", "client_callable": True,
        }],
    }


def test_script_include_bare_name_finds_every_scope():
    r = verbs.now_script_include("Utils")
    assert [m["api_name"] for m in r["matches"]] == ["global.Utils", "sn_example.Utils"]


@pytest.mark.parametrize("asked, similar", [("utils", ["global.Utils", "sn_example.Utils"]),
                                            ("GLOBAL.utils", ["global.Utils"]),
                                            ("Moment.min.js", ["sn_example.moment.min.js"])])
def test_script_include_names_are_case_sensitive_but_a_near_miss_is_named(asked, similar):
    r = verbs.now_script_include(asked)
    assert r["exists"] is False
    assert r["similar"] == similar


@pytest.mark.parametrize("asked", ["moment.min.js", "sn_example.moment.min.js"])
def test_script_include_name_can_hold_a_dot(asked):
    r = verbs.now_script_include(asked)
    assert [m["api_name"] for m in r["matches"]] == ["sn_example.moment.min.js"]


def test_script_include_miss_does_not_claim_the_name_is_free():
    r = verbs.now_script_include("Nope")
    assert r["exists"] is False and "similar" not in r
    assert "may still exist" in r["reason"]


@pytest.mark.parametrize("api_name, caller, expected, why", [
    ("global.Utils", "sn_example", True, "all application scopes"),
    ("sn_example.Utils", "sn_example", True, "same scope"),
    ("sn_example.Utils", "global", False, "own scope only"),
    ("sn_example.Tracked", "global", True, "all application scopes"),
    ("sn_example.Guarded", "global", None, "sys_restricted_caller_access"),
    ("sn_example.Guarded", "sn_example", True, "same scope"),
    ("global.Retired", "global", False, "inactive"),
    ("global.Legacy", "sn_example", None, "neither public nor package_private"),
    ("global.Legacy", "global", True, "same scope"),
])
def test_script_include_callable_from(api_name, caller, expected, why):
    [match] = verbs.now_script_include(api_name, caller_scope=caller)["matches"]
    assert match["callable"] is expected
    assert why in match["why"]


@pytest.mark.parametrize("changes, caller, expected, why", [
    ({"scope": "", "access": "package_private"}, "x_app", None, "doesn't say which scope"),
    ({"scope": "", "access": "package_private"}, "", None, "doesn't say which scope"),
    ({"scope": ""}, "x_app", True, "all application scopes"),
    ({"caller_access": "3"}, "x_app", None, "caller_access is '3'"),
])
def test_script_include_callable_is_none_when_the_snapshot_cannot_say(changes, caller, expected, why):
    rec = {"scope": "sn_example", "active": True, "access": "public", "caller_access": "", **changes}
    answer, reason = verbs._callable_from(rec, caller)
    assert answer is expected
    assert why in reason


def test_script_include_true_from_another_scope_names_the_callers_own_privilege():
    [other] = verbs.now_script_include("global.Utils", caller_scope="sn_example")["matches"]
    [same] = verbs.now_script_include("global.Utils", caller_scope="global")["matches"]
    assert "cross-scope privilege" in other["why"] and same["why"] == "same scope"


def test_script_include_notes_a_caller_scope_it_does_not_know():
    # "Example" is the label of sn_example: taken as a scope, it would answer False for no visible reason.
    r = verbs.now_script_include("sn_example.Utils", caller_scope="Example")
    assert r["matches"][0]["callable"] is False
    assert "not its label" in r["note"]
    for known in ("sn_example", "global"):
        assert "note" not in verbs.now_script_include("sn_example.Utils", caller_scope=known)


def test_script_include_on_a_snapshot_without_the_file(tmp_path):
    from now_config.loader import SnapshotNotFound

    verbs.use_snapshot(tmp_path)
    with pytest.raises(SnapshotNotFound, match="script-includes.json"):
        verbs.now_script_include("Utils")
