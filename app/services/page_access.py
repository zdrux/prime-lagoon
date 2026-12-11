import json
from typing import Dict, List

from fastapi import HTTPException
from sqlmodel import Session

from app.models import AppConfig, User


PAGE_ACCESS_CONFIG_KEY = "PAGE_ACCESS_CONFIG"
PAGE_EDIT_ACCESS_CONFIG_KEY = "PAGE_EDIT_ACCESS_CONFIG"

ROLES = ["user", "operator", "admin"]
ROLE_LABELS = {
    "user": "User",
    "operator": "Operator",
    "admin": "Admin",
}

PAGE_DEFINITIONS: List[Dict[str, str]] = [
    {
        "key": "dashboard",
        "label": "All Clusters",
        "description": "Main cluster inventory dashboard.",
        "default_role": "user",
    },
    {
        "key": "cluster_nodes",
        "label": "Cluster Tab: Nodes",
        "description": "Per-cluster Nodes sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_machines",
        "label": "Cluster Tab: Machines",
        "description": "Per-cluster Machines sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_machinesets",
        "label": "Cluster Tab: MachineSets",
        "description": "Per-cluster MachineSets sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_projects",
        "label": "Cluster Tab: Projects",
        "description": "Per-cluster Projects sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_storage",
        "label": "Cluster Tab: PV/PVC Storage",
        "description": "Per-cluster PV/PVC Storage sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_autoscalers",
        "label": "Cluster Tab: Autoscalers",
        "description": "Per-cluster MachineAutoscalers sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_servicemesh",
        "label": "Cluster Tab: Service Mesh",
        "description": "Per-cluster Service Mesh sub-page tab and telemetry.",
        "default_role": "admin",
    },
    {
        "key": "cluster_argocd",
        "label": "Cluster Tab: ArgoCD",
        "description": "Per-cluster ArgoCD sub-page tab and application details.",
        "default_role": "admin",
    },
    {
        "key": "cluster_redis",
        "label": "Cluster Tab: Redis",
        "description": "Per-cluster Redis Enterprise sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "cluster_kafka",
        "label": "Cluster Tab: Kafka",
        "description": "Per-cluster Kafka (Strimzi) topics and broker metrics sub-page tab.",
        "default_role": "user",
    },
    {
        "key": "audit_rules",
        "label": "Compliance Rules",
        "description": "Compliance rule library.",
        "default_role": "user",
        "edit_default_role": "operator",
        "edit_minimum_role": "operator",
    },
    {
        "key": "compliance",
        "label": "Run Compliance",
        "description": "Compliance run and results page.",
        "default_role": "user",
    },
    {
        "key": "reports",
        "label": "Reports",
        "description": "Run saved or ad-hoc reports against selected clusters and view their results.",
        "default_role": "operator",
        "minimum_role": "operator",
        "edit_default_role": "admin",
        "edit_minimum_role": "admin",
    },
    {
        "key": "mapid_mappings",
        "label": "MAPID Mappings",
        "description": "Central registry mapping Application MAPIDs to App Name and LOB.",
        "default_role": "user",
        "edit_default_role": "operator",
        "edit_minimum_role": "operator",
    },
    {
        "key": "license_analytics",
        "label": "License Analytics (MAPID)",
        "description": "Fleet-wide license analytics and MAPID attribution.",
        "default_role": "operator",
    },
    {
        "key": "storage_analytics",
        "label": "Storage Analytics",
        "description": "Fleet-wide PV/PVC storage analytics.",
        "default_role": "operator",
    },
    {
        "key": "operators",
        "label": "Cluster Operators",
        "description": "Fleet-wide operator matrix and pending upgrade signals.",
        "default_role": "operator",
    },
    {
        "key": "redis",
        "label": "Redis Enterprise",
        "description": "Fleet-wide Redis Enterprise version matrix and database catalog.",
        "default_role": "user",
    },
    {
        "key": "kafka",
        "label": "Kafka (Strimzi)",
        "description": "Fleet-wide Kafka clusters, topics, storage retention, and broker health.",
        "default_role": "user",
    },
    {
        "key": "tools",
        "label": "Tools (LDAP Lookup)",
        "description": "Search directory users, groups, and memberships across configured LDAP domains.",
        "default_role": "operator",
    },
    {
        "key": "admin",
        "label": "Cluster Config and Snapshots",
        "description": "Cluster configuration, scheduler, snapshots, and DB stats.",
        "default_role": "operator",
        "edit_default_role": "operator",
        "edit_minimum_role": "operator",
    },
]

LEGACY_CLUSTER_RESOURCE_KEYS = (
    "cluster_nodes",
    "cluster_machines",
    "cluster_machinesets",
    "cluster_projects",
    "cluster_autoscalers",
)

PAGE_DEFAULTS = {page["key"]: page["default_role"] for page in PAGE_DEFINITIONS}
PAGE_MINIMUMS = {
    page["key"]: page["minimum_role"]
    for page in PAGE_DEFINITIONS
    if page.get("minimum_role")
}
PAGE_EDIT_DEFAULTS = {
    page["key"]: page["edit_default_role"]
    for page in PAGE_DEFINITIONS
    if page.get("edit_default_role")
}
PAGE_EDIT_MINIMUMS = {
    page["key"]: page["edit_minimum_role"]
    for page in PAGE_DEFINITIONS
    if page.get("edit_minimum_role")
}


def normalize_role(role: str) -> str:
    role = (role or "").lower()
    return role if role in ROLES else "user"


def enforce_minimum_role(page_key: str, role: str) -> str:
    normalized = normalize_role(role)
    minimum = PAGE_MINIMUMS.get(page_key)
    if minimum and ROLES.index(normalized) < ROLES.index(minimum):
        return minimum
    return normalized


def enforce_edit_minimum_role(page_key: str, role: str, view_role: str = "user") -> str:
    normalized = normalize_role(role)
    floor = PAGE_EDIT_MINIMUMS.get(page_key, "operator")
    if ROLES.index(normalized) < ROLES.index(floor):
        normalized = floor
    v_norm = normalize_role(view_role)
    if ROLES.index(normalized) < ROLES.index(v_norm):
        normalized = v_norm
    return normalized


def get_page_access_config(session: Session) -> Dict[str, str]:
    config = session.get(AppConfig, PAGE_ACCESS_CONFIG_KEY)
    saved = {}
    if config and config.value:
        try:
            saved = json.loads(config.value)
        except json.JSONDecodeError:
            saved = {}

    access = PAGE_DEFAULTS.copy()
    legacy_cluster_res = saved.get("cluster_resources")
    if legacy_cluster_res:
        for key in LEGACY_CLUSTER_RESOURCE_KEYS:
            if key not in saved:
                access[key] = enforce_minimum_role(key, legacy_cluster_res)
    for key, value in saved.items():
        if key in access:
            access[key] = enforce_minimum_role(key, value)
    return access


def get_page_edit_access_config(session: Session) -> Dict[str, str]:
    view_cfg = get_page_access_config(session)
    config = session.get(AppConfig, PAGE_EDIT_ACCESS_CONFIG_KEY)
    saved = {}
    if config and config.value:
        try:
            saved = json.loads(config.value)
        except json.JSONDecodeError:
            saved = {}

    edit_access: Dict[str, str] = {}
    for key, default_edit in PAGE_EDIT_DEFAULTS.items():
        raw = saved.get(key, default_edit)
        edit_access[key] = enforce_edit_minimum_role(key, raw, view_cfg.get(key, "user"))
    return edit_access


def set_page_access_config(session: Session, access: Dict[str, str]) -> Dict[str, str]:
    clean = PAGE_DEFAULTS.copy()
    for key, value in access.items():
        if key in clean:
            clean[key] = enforce_minimum_role(key, value)

    config = session.get(AppConfig, PAGE_ACCESS_CONFIG_KEY)
    if not config:
        config = AppConfig(key=PAGE_ACCESS_CONFIG_KEY)
    config.value = json.dumps(clean, sort_keys=True)
    session.add(config)
    session.commit()
    return clean


def set_page_edit_access_config(
    session: Session, edit_access: Dict[str, str], view_access: Dict[str, str] | None = None
) -> Dict[str, str]:
    view_cfg = view_access if view_access is not None else get_page_access_config(session)
    clean: Dict[str, str] = {}
    for key, default_edit in PAGE_EDIT_DEFAULTS.items():
        raw = edit_access.get(key, default_edit)
        clean[key] = enforce_edit_minimum_role(key, raw, view_cfg.get(key, "user"))

    config = session.get(AppConfig, PAGE_EDIT_ACCESS_CONFIG_KEY)
    if not config:
        config = AppConfig(key=PAGE_EDIT_ACCESS_CONFIG_KEY)
    config.value = json.dumps(clean, sort_keys=True)
    session.add(config)
    session.commit()
    return clean


def role_allows(user: User, required_role: str) -> bool:
    if not user:
        return False
    user_role = "admin" if user.is_admin else normalize_role(user.role)
    return ROLES.index(user_role) >= ROLES.index(normalize_role(required_role))


def user_can_access_page(user: User, page_key: str, session: Session) -> bool:
    required_role = get_page_access_config(session).get(page_key, PAGE_DEFAULTS.get(page_key, "user"))
    return role_allows(user, required_role)


def user_can_edit_page(user: User, page_key: str, session: Session) -> bool:
    if not user_can_access_page(user, page_key, session):
        return False
    required_role = get_page_edit_access_config(session).get(page_key, PAGE_EDIT_DEFAULTS.get(page_key, "admin"))
    return role_allows(user, required_role)


def require_page_access(page_key: str, user: User, session: Session) -> User:
    if not user_can_access_page(user, page_key, session):
        required = ROLE_LABELS[get_page_access_config(session).get(page_key, PAGE_DEFAULTS.get(page_key, "user"))]
        raise HTTPException(status_code=403, detail=f"{required} permissions required")
    return user


def require_page_edit_access(page_key: str, user: User, session: Session) -> User:
    if not user_can_edit_page(user, page_key, session):
        required = ROLE_LABELS[get_page_edit_access_config(session).get(page_key, PAGE_EDIT_DEFAULTS.get(page_key, "admin"))]
        raise HTTPException(status_code=403, detail=f"{required} permissions required")
    return user


def template_page_access(user: User, session: Session) -> Dict[str, bool]:
    return {
        page["key"]: user_can_access_page(user, page["key"], session)
        for page in PAGE_DEFINITIONS
    }


def template_page_edit_access(user: User, session: Session) -> Dict[str, bool]:
    return {
        key: user_can_edit_page(user, key, session)
        for key in PAGE_EDIT_DEFAULTS
    }
