"""The now-config verbs as plain functions: no MCP import, safe under App Control.

Read-only lookups over an instance-config snapshot (see `loader.py`). Lookups
that are intrinsically existence-checks (`now_field_exists`, `now_role_exists`)
return `{exists: bool, ...}`; absolute lookups raise `ValueError` on miss so a
caller sees a typo as an error, not as "found but empty."

Import these directly to use the verbs as a library; `server.py` registers the
same functions as MCP tools.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from now_config.loader import Snapshot, SnapshotNotFound

__all__ = [
    "use_snapshot",
    "now_table_columns",
    "now_field_exists",
    "now_choice_values",
    "now_role_exists",
    "now_scope_info",
    "now_catalog_item",
    "now_property",
    "now_script_include",
]
_snapshot: Snapshot | None = None


def use_snapshot(root: str | Path | None = None) -> None:
    """Point the verbs at a snapshot directory, or reset to auto-discovery.

    `root` is the directory that holds `schema/tables.json` (the
    `instance-config/` folder itself). `None` drops the cached snapshot so the
    next call resolves it again (`INSTANCE_CONFIG_ROOT`, then the CWD walk).
    """
    global _snapshot
    _snapshot = Snapshot(Path(root)) if root is not None else None


def _snap() -> Snapshot:
    global _snapshot
    if _snapshot is None:
        _snapshot = Snapshot()
    return _snapshot


def now_table_columns(
    table: str,
    include_inherited: bool = False,
) -> list[dict[str, Any]]:
    """Return the column dictionary for a ServiceNow table.

    Reads from the snapshot's `schema/columns.json`. Each row has
    `element`, `column_label`, `internal_type`, `max_length`, `mandatory`,
    `read_only`, `active`, `default_value`, `reference`, `scope`.

    Direct columns only by default. Pass `include_inherited=True` to walk the
    `super_class` chain and merge in columns from every ancestor table; each
    inherited row carries an `_inherited_from: <table>` key so the source is
    explicit.

    Raises ValueError if the table is not in the snapshot — treat that as a
    typo, not an empty result.
    """
    snap = _snap()
    cols = snap.columns()
    if table not in cols and table not in snap.tables():
        raise ValueError(
            f"Table {table!r} not in instance-config snapshot. "
            "Check the spelling or re-export instance-config."
        )
    out: list[dict[str, Any]] = list(cols.get(table, []))
    if include_inherited:
        seen: set[str] = {row.get("element", "") for row in out}
        for ancestor in snap.ancestor_tables(table):
            for row in cols.get(ancestor, []):
                element = row.get("element", "")
                if element in seen:
                    continue
                seen.add(element)
                out.append({**row, "_inherited_from": ancestor})
    return out


def now_field_exists(table: str, field: str) -> dict[str, Any]:
    """Check whether a field exists on a table, walking the `super_class` chain.

    Returns `{exists: True, internal_type, reference, mandatory, read_only,
    column_label, inherited_from?}` if found. `inherited_from` is the ancestor
    table name when the field comes from inheritance, or omitted when it's
    defined directly on the table.

    Returns `{exists: False, reason}` if not found. `reason` distinguishes
    "table missing" from "field missing on a known table" so the agent can
    decide whether the table name itself is wrong.
    """
    snap = _snap()
    cols = snap.columns()
    tables = snap.tables()
    if table not in cols and table not in tables:
        return {"exists": False, "reason": f"Table {table!r} not in snapshot"}

    chain = [table] + snap.ancestor_tables(table)
    for source in chain:
        for row in cols.get(source, []):
            if row.get("element") == field:
                result: dict[str, Any] = {
                    "exists": True,
                    "internal_type": row.get("internal_type"),
                    "reference": row.get("reference") or None,
                    "mandatory": row.get("mandatory", False),
                    "read_only": row.get("read_only", False),
                    "column_label": row.get("column_label"),
                }
                if source != table:
                    result["inherited_from"] = source
                return result
    return {
        "exists": False,
        "reason": (
            f"Field {field!r} not defined on {table!r} "
            f"or any ancestor in {chain[1:] if len(chain) > 1 else 'no parents'}"
        ),
    }


def now_choice_values(
    table: str,
    field: str,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    """Return valid choice `{value, label}` pairs for a `<table>.<field>` choice list.

    Active-only by default. Pass `include_inactive=True` to include retired
    choices (carries an extra `inactive` key per row).

    Walks the `super_class` chain: if `<table>.<field>` isn't in the snapshot
    directly, looks for the field on each ancestor. The response includes
    `_inherited_from: <ancestor>` in each row when the choice list is inherited.

    Raises ValueError if no ancestor in the chain defines the choice list.
    """
    snap = _snap()
    choices = snap.choices()
    chain = [table] + snap.ancestor_tables(table)
    matched_source: str | None = None
    rows: list[dict[str, Any]] = []
    for source in chain:
        key = f"{source}.{field}"
        if key in choices:
            matched_source = source
            rows = choices[key]
            break
    if matched_source is None:
        raise ValueError(
            f"No choice list for {table}.{field!r} (or any ancestor in {chain[1:] or 'no parents'}) "
            "in instance-config snapshot. Either the field has no choices, or the snapshot is stale."
        )
    out: list[dict[str, Any]] = []
    inherited = matched_source != table
    for row in rows:
        inactive = bool(row.get("inactive", False))
        if inactive and not include_inactive:
            continue
        entry: dict[str, Any] = {"value": row.get("value"), "label": row.get("label")}
        if include_inactive:
            entry["inactive"] = inactive
        if inherited:
            entry["_inherited_from"] = matched_source
        out.append(entry)
    return out


def now_role_exists(role: str) -> dict[str, Any]:
    """Check whether a role exists, returning its description if so.

    Returns `{exists: True, name, description, elevated_privilege, scope}`
    or `{exists: False}`.
    """
    roles = _snap().roles()
    rec = roles.get(role)
    if rec is None:
        return {"exists": False}
    return {
        "exists": True,
        "name": rec.get("name", role),
        "description": rec.get("description", ""),
        "elevated_privilege": rec.get("elevated_privilege", False),
        "scope": rec.get("scope", ""),
    }


def now_scope_info(scope: str) -> dict[str, Any]:
    """Look up a scope by its scope identifier (e.g. `sn_customerservice`).

    Returns `{sys_id, name, scope, version, vendor, active}`.

    Raises ValueError if the scope is not in the snapshot — likely a typo or a
    scope that isn't installed on the snapshotted instance.
    """
    scopes = _snap().scopes()
    rec = scopes.get(scope)
    if rec is None:
        raise ValueError(
            f"Scope {scope!r} not in instance-config snapshot. "
            "If you expect it to be installed, re-export instance-config."
        )
    return {
        "sys_id": rec.get("sys_id"),
        "name": rec.get("name"),
        "scope": rec.get("scope", scope),
        "version": rec.get("version"),
        "vendor": rec.get("vendor", ""),
        "active": rec.get("active", True),
    }


def now_catalog_item(sys_id_or_name: str) -> dict[str, Any]:
    """Look up a catalog item by sys_id or by exact name match.

    sys_id lookup is O(1); name lookup is a linear scan (~hundreds of items).
    Returns `{sys_id, name, short_description, active, category, price,
    recurring_price, flow_designer_flow}`.

    Raises ValueError if not found.
    """
    items = _snap().catalog_items()
    rec = items.get(sys_id_or_name)
    sys_id = sys_id_or_name
    if rec is None:
        for sid, candidate in items.items():
            if candidate.get("name") == sys_id_or_name:
                rec = candidate
                sys_id = sid
                break
    if rec is None:
        raise ValueError(
            f"No catalog item with sys_id or name {sys_id_or_name!r} in snapshot."
        )
    return {
        "sys_id": sys_id,
        "name": rec.get("name"),
        "short_description": rec.get("short_description", ""),
        "active": rec.get("active", True),
        "category": rec.get("category", ""),
        "price": rec.get("price", ""),
        "recurring_price": rec.get("recurring_price", ""),
        "flow_designer_flow": rec.get("flow_designer_flow", ""),
    }


def now_property(name: str) -> dict[str, Any]:
    """Look up a sys_properties record by name.

    Returns `{sys_id, name, value, description, type, scope}`.

    Raises ValueError if the property is not in the snapshot — useful for
    verifying that a property the agent wants to read actually exists before
    referencing it in generated code.
    """
    props = _snap().properties()
    rec = props.get(name)
    if rec is None:
        raise ValueError(
            f"Property {name!r} not in instance-config snapshot. "
            "If you expect it to be set, re-export instance-config."
        )
    return {
        "sys_id": rec.get("sys_id"),
        "name": name,
        "value": rec.get("value", ""),
        "description": rec.get("description", ""),
        "type": rec.get("type", ""),
        "scope": rec.get("scope", ""),
    }


def _callable_from(rec: dict[str, Any], caller_scope: str) -> tuple[bool | None, str]:
    """Can server code in `caller_scope` call this Script Include? None: the snapshot can't say."""
    if not rec.get("active", False):
        return False, "it is inactive"
    scope = rec.get("scope", "")
    if scope and scope == caller_scope:
        return True, "same scope"
    access = rec.get("access", "")
    if access == "package_private":
        if not scope:
            return None, "accessible from its own scope only, and the snapshot doesn't say which scope that is"
        return False, f"accessible from its own scope only ({scope})"
    if access != "public":
        return None, f"its access is {access!r}, neither public nor package_private; test it on the instance"
    caller_access = rec.get("caller_access", "")
    if caller_access == "2":
        return None, (
            "Caller Restriction: another scope needs an approved sys_restricted_caller_access "
            "record, which the snapshot doesn't hold"
        )
    if caller_access not in ("", "1"):
        return None, f"its caller_access is {caller_access!r}, a value this doesn't know; test it on the instance"
    return True, (
        "accessible from all application scopes; the calling app may still need a cross-scope "
        "privilege of its own, which the snapshot doesn't hold"
    )


def now_script_include(name: str, caller_scope: str | None = None) -> dict[str, Any]:
    """Check whether a Script Include exists, in which scope, and who can call it.

    Use it before creating a Script Include (is the name taken?) and before calling
    one from another scope. `name` is an api_name (`global.IncidentUtils`) or a bare
    name (`IncidentUtils`), which is looked up in every scope. A bare name can hold a dot
    (`moment.min.js`). Names are case-sensitive.

    Returns `{exists: True, matches: [...]}`. Each match has `api_name`, `name`,
    `scope`, `sys_id`, `active`, `access` (`public` or `package_private`; old rows can be blank),
    `caller_access` (`1` Caller Tracking, `2` Caller Restriction, or blank) and
    `client_callable` (callable through GlideAjax).

    Pass `caller_scope`, a scope identifier such as `x_acme_app` or `global`, to add
    `callable` and `why` to each match. `callable` is True, False, or None when the
    snapshot can't say; `why` gives the reason. It covers the Script Include's own
    settings, not the calling app's cross-scope privileges.

    Returns `{exists: False, reason}` if not found, plus `similar` when names differ
    only by case. A miss is not proof that the name is free: rows the export user
    can't read, or created since the export, are not in the snapshot.
    """
    snap = _snap()
    includes = snap.script_includes()
    # Not "a dot means api_name": a Script Include's own name can hold one.
    found = [name] if name in includes else sorted(k for k, rec in includes.items() if rec.get("name") == name)
    if not found:
        folded = name.casefold()
        similar = sorted(
            k for k, rec in includes.items()
            if folded in (k.casefold(), str(rec.get("name", "")).casefold())
        )
        miss: dict[str, Any] = {
            "exists": False,
            "reason": (
                f"No Script Include {name!r} in the snapshot. It may still exist: rows the export "
                "user can't read, or created since the export, are missing from it."
            ),
        }
        if similar:
            miss["similar"] = similar
        return miss

    matches = []
    for api_name in found:
        rec = includes[api_name]
        match: dict[str, Any] = {
            "api_name": api_name,
            "name": rec.get("name"),
            "scope": rec.get("scope"),
            "sys_id": rec.get("sys_id"),
            "active": rec.get("active", False),
            "access": rec.get("access", ""),
            "caller_access": rec.get("caller_access", ""),
            "client_callable": rec.get("client_callable", False),
        }
        if caller_scope is not None:
            match["callable"], match["why"] = _callable_from(rec, caller_scope)
        matches.append(match)
    out: dict[str, Any] = {"exists": True, "matches": matches}
    if caller_scope is not None:
        try:
            known = caller_scope in snap.scopes()
        except SnapshotNotFound:  # an export that couldn't read sys_scope: nothing to check against
            known = True
        if not known:
            out["note"] = (
                f"caller_scope {caller_scope!r} is not in the snapshot. Fine for a new app; "
                "otherwise check that it is the scope identifier, not its label."
            )
    return out
